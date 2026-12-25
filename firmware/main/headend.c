// LAN protocol v1: authenticated control polling, ordered 20-ms PCM upload,
// and acknowledged mono PCM paging. No network work runs in the mic task.
#include "headend.h"
#include "board.h"
#include "audio.h"
#include "mic.h"
#include "preferences.h"
#include "space.h"
#include "wake.h"
#include "preroll.h"
#include "intercom.h"
#include "barge.h"
#include <ctype.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include "cJSON.h"
#include "esp_heap_caps.h"
#include "esp_http_client.h"
#include "esp_random.h"
#include "esp_timer.h"
#include "nvs.h"
#include "freertos/FreeRTOS.h"
#include "freertos/task.h"

typedef struct { char url[101],unit[17],token[65]; } config_t;
typedef enum { UNPAIRED,OFFLINE,READY,STARTING,LISTENING,PROCESSING,PAGING,ERROR } state_t;
static config_t configuration;
static portMUX_TYPE guard=portMUX_INITIALIZER_UNLOCKED;
static voice_block_t *storage;
static voice_buffer_t buffer;
static TaskHandle_t worker;
static bool configured,requested,cancelled,paging,uploading,updating;
typedef struct { char url[101],code[9],nonce[33]; } pair_request_t;
static pair_request_t pair_request;
static bool pair_pending,pair_running;
typedef enum { PAIR_IDLE,PAIR_WORKING,PAIR_DONE,PAIR_WIFI,PAIR_CODE,PAIR_LIMIT,PAIR_NETWORK,PAIR_STORAGE,PAIR_INVALID,PAIR_BUSY } pair_state_t;
static pair_state_t pair_state;
static unsigned sent,failures,completed,pages_done,stack_min,aborted,input_gaps;
static int64_t capture_started;
static int64_t last_contact;
static state_t state;
static char wake_model[97];
static bool reply_interrupted;
static voice_followup_t followup_gate;
static char followup_page[33],capture_followup_page[33];
static headend_panel_t panel_data;
static char dismissed_ids[8][17];
static unsigned dismissed_count;
static char poll_response[2560];
static int64_t next_timer_chime_us;
static bool safe_id(const char *value,unsigned length,bool exact);
static bool save_configuration(const char *url,const char *unit_id,const char *token);

static bool is_dismissed_locked(const char *id)
{
    for (unsigned i=0;i<dismissed_count;++i)
        if (!strcmp(dismissed_ids[i],id)) return true;
    return false;
}
static void record_dismissed_locked(const char *id)
{
    if (!id || !safe_id(id,16,true) || is_dismissed_locked(id)) return;
    if (dismissed_count==8) {
        memmove(dismissed_ids[0],dismissed_ids[1],7*sizeof(dismissed_ids[0]));
        --dismissed_count;
    }
    snprintf(dismissed_ids[dismissed_count++],sizeof(dismissed_ids[0]),"%s",id);
}

void headend_panel(headend_panel_t *out)
{ portENTER_CRITICAL(&guard); *out=panel_data; portEXIT_CRITICAL(&guard); }

static void update_panel(const cJSON *root)
{
    const cJSON *p=cJSON_GetObjectItemCaseSensitive(root,"panel");
    if (!cJSON_IsObject(p)) return;
    const cJSON *epoch=cJSON_GetObjectItemCaseSensitive(p,"unix_time"),*offset=cJSON_GetObjectItemCaseSensitive(p,"utc_offset");
    if (!cJSON_IsNumber(epoch) || epoch->valuedouble<1577836800 || epoch->valuedouble>4102444800.0 ||
        !cJSON_IsNumber(offset) || offset->valuedouble < -50400 || offset->valuedouble>50400) return;
    headend_panel_t next={.clock_ready=true,.unix_time=(int64_t)epoch->valuedouble,.utc_offset=offset->valueint,
                         .synced_us=esp_timer_get_time(),.weather_code=-1,.units='F'};
    const cJSON *place=cJSON_GetObjectItemCaseSensitive(p,"location"),*units=cJSON_GetObjectItemCaseSensitive(p,"units"),
                *weather=cJSON_GetObjectItemCaseSensitive(p,"weather_state"),*temp=cJSON_GetObjectItemCaseSensitive(p,"temperature"),
                *code=cJSON_GetObjectItemCaseSensitive(p,"weather_code"),*observed=cJSON_GetObjectItemCaseSensitive(p,"observed_at");
    if (cJSON_IsString(place)) snprintf(next.location,sizeof(next.location),"%.32s",place->valuestring);
    const cJSON *name=cJSON_GetObjectItemCaseSensitive(p,"device_name");
    if (cJSON_IsString(name)) snprintf(next.device_name,sizeof(next.device_name),"%.24s",name->valuestring);
    const cJSON *llm=cJSON_GetObjectItemCaseSensitive(p,"llm_provider");
    if (cJSON_IsString(llm)) {
        if (!strcmp(llm->valuestring,"local")) next.llm_provider=HEADEND_LLM_PI;
        else if (!strcmp(llm->valuestring,"remote")) next.llm_provider=HEADEND_LLM_GPU;
    }
    if (cJSON_IsString(units) && !strcmp(units->valuestring,"C")) next.units='C';
    if (cJSON_IsString(weather)) snprintf(next.weather_state,sizeof(next.weather_state),"%.15s",weather->valuestring);
    if (!strcmp(next.weather_state,"ready") && cJSON_IsNumber(temp) && temp->valuedouble>=-150 && temp->valuedouble<=180 &&
        cJSON_IsNumber(code) && code->valueint>=0 && code->valueint<=99 && cJSON_IsNumber(observed) &&
        observed->valuedouble>=1577836800 && observed->valuedouble<=4102444800.0) {
        next.weather_ready=true;next.temperature=temp->valueint;next.weather_code=code->valueint;
        next.observed_at=(int64_t)observed->valuedouble;
    }
    const cJSON *timers=cJSON_GetObjectItemCaseSensitive(p,"timers");
    char server_ids[HEADEND_MAX_TIMERS][17];
    unsigned server_count=0;
    if (cJSON_IsArray(timers)) {
        const cJSON *item=NULL;
        cJSON_ArrayForEach(item,timers) {
            if (next.timer_count>=HEADEND_MAX_TIMERS) break;
            const cJSON *tid=cJSON_GetObjectItemCaseSensitive(item,"id"),
                        *tlabel=cJSON_GetObjectItemCaseSensitive(item,"label"),
                        *tend=cJSON_GetObjectItemCaseSensitive(item,"end_unix"),
                        *tdur=cJSON_GetObjectItemCaseSensitive(item,"duration_s");
            if (!cJSON_IsString(tid) || !safe_id(tid->valuestring,16,true) ||
                !cJSON_IsNumber(tend) || tend->valuedouble<1577836800 || tend->valuedouble>4102444800.0) continue;
            if (server_count<HEADEND_MAX_TIMERS) snprintf(server_ids[server_count++],17,"%s",tid->valuestring);
            headend_timer_t *dst=&next.timers[next.timer_count];
            snprintf(dst->id,sizeof(dst->id),"%s",tid->valuestring);
            const char *raw_lbl=(cJSON_IsString(tlabel) && tlabel->valuestring[0])?tlabel->valuestring:"TIMER";
            size_t li=0;
            for (;raw_lbl[li] && li<sizeof(dst->label)-1;++li) {
                unsigned char ch=(unsigned char)raw_lbl[li];
                dst->label[li]=(ch>=32 && ch<=126)?(char)toupper(ch):' ';
            }
            dst->label[li]=0;
            dst->duration_s=(cJSON_IsNumber(tdur) && tdur->valueint>0)?tdur->valueint:60;
            int64_t delta_s=(int64_t)tend->valuedouble-next.unix_time;
            dst->deadline_us=next.synced_us+delta_s*1000000LL;
            ++next.timer_count;
        }
    }
    portENTER_CRITICAL(&guard);
    // Filter any locally dismissed timers not yet acknowledged, and prune acknowledged IDs.
    if (cJSON_IsArray(timers)) {
        unsigned write_idx=0;
        for (unsigned i=0;i<next.timer_count;++i) {
            if (!is_dismissed_locked(next.timers[i].id)) next.timers[write_idx++]=next.timers[i];
        }
        next.timer_count=write_idx;
        unsigned kept=0;
        for (unsigned d=0;d<dismissed_count;++d) {
            bool still_on_server=false;
            for (unsigned s=0;s<server_count;++s)
                if (!strcmp(dismissed_ids[d],server_ids[s])) { still_on_server=true;break; }
            if (still_on_server) {
                if (kept!=d) memcpy(dismissed_ids[kept],dismissed_ids[d],sizeof(dismissed_ids[0]));
                ++kept;
            }
        }
        dismissed_count=kept;
    }
    panel_data=next;
    portEXIT_CRITICAL(&guard);
}

void headend_dismiss_timer(const char *id)
{
    if (!id || !id[0]) return;
    portENTER_CRITICAL(&guard);
    record_dismissed_locked(id);
    unsigned w=0;
    for (unsigned i=0;i<panel_data.timer_count;++i) {
        if (strcmp(panel_data.timers[i].id,id)) panel_data.timers[w++]=panel_data.timers[i];
    }
    panel_data.timer_count=w;
    portEXIT_CRITICAL(&guard);
    if (worker) xTaskNotifyGive(worker);
}

bool headend_dismiss_ringing(int64_t now)
{
    bool any=false;
    portENTER_CRITICAL(&guard);
    unsigned w=0;
    for (unsigned i=0;i<panel_data.timer_count;++i) {
        int64_t elapsed=now-panel_data.timers[i].deadline_us;
        if (elapsed>=0 && elapsed<60000000LL) {
            record_dismissed_locked(panel_data.timers[i].id);
            any=true;
        } else panel_data.timers[w++]=panel_data.timers[i];
    }
    panel_data.timer_count=w;
    portEXIT_CRITICAL(&guard);
    if (any) {
        audio_stop();
        if (worker) xTaskNotifyGive(worker);
    }
    return any;
}

static void set_state(state_t value)
{ portENTER_CRITICAL(&guard); state=value; portEXIT_CRITICAL(&guard); }
static bool wifi_ready(void) { return !strcmp(network_state(),"CONNECTED"); }
static bool safe_id(const char *value,unsigned length,bool exact)
{
    size_t size=strlen(value);
    if (!size || size>length || (exact && size!=length)) return false;
    for (const char *p=value;*p;++p)
        if (!isalnum((unsigned char)*p) && *p!='_' && *p!='-' && *p!='.') return false;
    return true;
}
static bool safe_url(const char *url)
{
    unsigned a,b,c,d; int used=0;
    if (sscanf(url,"http://%u.%u.%u.%u:8765%n",&a,&b,&c,&d,&used)!=4 || used!=(int)strlen(url)) return false;
    if (a>255 || b>255 || c>255 || d>255) return false;
    return a==10 || (a==172 && b>=16 && b<=31) || (a==192 && b==168);
}
static esp_http_client_handle_t client(const config_t *cfg,const char *path,esp_http_client_method_t method)
{
    char url[420],auth[80];
    snprintf(url,sizeof(url),"%s/api/units/%s/%s",cfg->url,cfg->unit,path);
    const esp_http_client_config_t options={.url=url,.timeout_ms=3000,.buffer_size=1024,.buffer_size_tx=1024};
    esp_http_client_handle_t handle=esp_http_client_init(&options);
    if (!handle) return NULL;
    snprintf(auth,sizeof(auth),"Bearer %s",cfg->token);
    esp_http_client_set_header(handle,"Authorization",auth);
    esp_http_client_set_method(handle,method);
    return handle;
}
static bool write_all(esp_http_client_handle_t handle,const void *data,unsigned length)
{
    unsigned sent_bytes=0;
    while (sent_bytes<length) {
        int result=esp_http_client_write(handle,(const char *)data+sent_bytes,length-sent_bytes);
        if (result<=0) return false;
        sent_bytes+=result;
    }
    return true;
}
static bool read_json(esp_http_client_handle_t handle,char *response,unsigned size)
{
    if (esp_http_client_fetch_headers(handle)<0) return false;
    int status=esp_http_client_get_status_code(handle);
    if (status<200 || status>=300) return false;
    int count=esp_http_client_read_response(handle,response,size-1);
    if (count<0 || count>=(int)size-1) return false;
    response[count]=0;
    portENTER_CRITICAL(&guard); last_contact=esp_timer_get_time(); portEXIT_CRITICAL(&guard);
    return true;
}
static bool request(const config_t *cfg,const char *path,const char *body,char *response,unsigned size)
{
    esp_http_client_handle_t handle=client(cfg,path,body?HTTP_METHOD_POST:HTTP_METHOD_GET);
    if (!handle) return false;
    if (body) esp_http_client_set_header(handle,"Content-Type","application/json");
    unsigned length=body?strlen(body):0;
    bool ok=esp_http_client_open(handle,length)==ESP_OK;
    if (ok && length) ok=write_all(handle,body,length);
    if (ok) ok=read_json(handle,response,size);
    esp_http_client_cleanup(handle);
    return ok;
}
bool headend_followup_waiting(void)
{ portENTER_CRITICAL(&guard); bool value=followup_gate.remaining>0; portEXIT_CRITICAL(&guard); return value; }
bool headend_listening(void)
{ portENTER_CRITICAL(&guard); bool value=buffer.capturing || followup_gate.remaining; portEXIT_CRITICAL(&guard); return value; }
bool headend_busy(void)
{ portENTER_CRITICAL(&guard); bool value=requested || uploading || buffer.session || paging || followup_gate.remaining || pair_pending || pair_running || updating; portEXIT_CRITICAL(&guard); return value || intercom_active(); }

// Reserve the same gate as paging, including against a poll already in flight.
bool headend_reserve_update(void)
{
    if (!worker || !wifi_ready() || mic_recording() || audio_is_playing() ||
        audio_clip_busy() || intercom_active() || barge_active()) return false;
    int64_t now=esp_timer_get_time();
    portENTER_CRITICAL(&guard);
    bool ok=configured && !requested && !uploading && !buffer.session && !paging &&
        !pair_pending && !pair_running && !updating && !followup_gate.remaining &&
        !panel_data.timer_count && panel_data.clock_ready && now-panel_data.synced_us<6000000;
    if (ok) updating=true;
    portEXIT_CRITICAL(&guard);
    return ok;
}
void headend_release_update(void)
{
    portENTER_CRITICAL(&guard); updating=false; portEXIT_CRITICAL(&guard);
    if (worker) xTaskNotifyGive(worker);
}
const char *headend_state(void)
{
    if (headend_followup_waiting()) return "FOLLOWUP";
    static const char *names[]={"UNPAIRED","OFFLINE","READY","STARTING","LISTENING","PROCESSING","PAGING","ERROR"};
    portENTER_CRITICAL(&guard); state_t value=state; portEXIT_CRITICAL(&guard);
    return names[value];
}
static bool start_capture(const char *model,bool followup)
{
    if (model && barge_ready()) return barge_interrupt();
    if (barge_active()) return false;
    if (intercom_active()) { if (model) intercom_end();return model!=NULL; }
    if (!storage || !worker || !wifi_ready() || mic_recording() || audio_is_playing() || audio_clip_busy()) return false;
    if (model && !safe_id(model,96,false)) return false;
    portENTER_CRITICAL(&guard);
    bool ok=configured && !updating && !requested && !uploading && !buffer.session && !paging && !pair_pending && !pair_running && last_contact>0 && esp_timer_get_time()-last_contact<10000000;
    if (followup) ok=ok && followup_gate.remaining;
    if (ok) ok=followup?voice_buffer_begin_followup(&buffer):model?voice_buffer_begin_auto(&buffer):voice_buffer_begin(&buffer);
    if (ok) {
        snprintf(wake_model,sizeof(wake_model),"%s",model?model:"");
        snprintf(capture_followup_page,sizeof(capture_followup_page),"%s",followup?followup_page:"");
        followup_gate.remaining=0;
        requested=true; cancelled=false; sent=0;capture_started=esp_timer_get_time();state=LISTENING;
    }
    portEXIT_CRITICAL(&guard);
    if (ok) xTaskNotifyGive(worker);
    return ok;
}
bool headend_start(const char *model) { return start_capture(model,false); }
void headend_stop(void)
{
    barge_cancel();
    if (intercom_active()) intercom_end();
    portENTER_CRITICAL(&guard);
    bool stop_audio=paging || uploading || requested;
    cancelled=true;requested=false;followup_gate.remaining=0;voice_buffer_end(&buffer);
    if (!uploading && !paging) state=configured?READY:UNPAIRED;
    portEXIT_CRITICAL(&guard);
    if (stop_audio) audio_stop();
}
void headend_feed(const int16_t *stereo,unsigned frames,bool vad_ready,bool speech)
{
    if (!storage || frames!=VOICE_BLOCK_SAMPLES) return;
    voice_block_t block;
    for (unsigned i=0;i<VOICE_BLOCK_SAMPLES;++i) block.pcm[i]=stereo[i*2];
    bool cache=!intercom_active() && !audio_is_playing() && !audio_clip_busy() && !mic_recording();
    portENTER_CRITICAL(&guard);
    buffer.use_vad=vad_ready;buffer.vad_speech=speech;
    voice_buffer_feed(&buffer,block.pcm,cache);
    bool follow=false;
    if (followup_gate.remaining) {
        if (!cache || !wake_enabled()) followup_gate.remaining=0;
        else follow=voice_followup_feed(&followup_gate,buffer.energies[(buffer.head+VOICE_HISTORY_BLOCKS-1)%VOICE_HISTORY_BLOCKS],vad_ready && speech);
    }
    portEXIT_CRITICAL(&guard);
    if (follow) start_capture(NULL,true);
}
void headend_barge_feed(const int16_t *mono)
{
    if (!storage) return;
    portENTER_CRITICAL(&guard);
    if (!buffer.session) voice_buffer_feed(&buffer,mono,true);
    portEXIT_CRITICAL(&guard);
}
void headend_audio_gap(void)
{
    barge_cancel();
    if (intercom_active()) intercom_end();
    if (!storage) return;
    portENTER_CRITICAL(&guard);
    ++input_gaps;followup_gate.remaining=0;voice_buffer_gap(&buffer);
    portEXIT_CRITICAL(&guard);
}
static bool upload(const config_t *cfg,const char *model)
{
    // Capture already began at the trigger, with its history bank frozen.
    // Keep every microphone block during the cue and connection setup. The
    // fixed live spool cannot overrun when networking is temporarily delayed.
    portENTER_CRITICAL(&guard);
    bool stopped=cancelled,automatic=buffer.automatic;unsigned prefix=buffer.prefix,limit=buffer.limit;int64_t start=capture_started;
    portEXIT_CRITICAL(&guard);
    if (stopped) return false;
    bool followup=capture_followup_page[0]!=0;
    unsigned cue=followup?0:audio_play_listen_cue();
    if (!followup && !cue) return false;
    portENTER_CRITICAL(&guard); stopped=cancelled || buffer.failed; portEXIT_CRITICAL(&guard);
    if (stopped) return false;
    esp_http_client_handle_t handle=client(cfg,"audio",HTTP_METHOD_POST);
    if (!handle) return false;
    char session[33];
    snprintf(session,sizeof(session),"%08lx%08lx%08lx%08lx",(unsigned long)esp_random(),(unsigned long)esp_random(),
             (unsigned long)esp_random(),(unsigned long)esp_random());
    esp_http_client_set_header(handle,"Content-Type","application/octet-stream");
    esp_http_client_set_header(handle,"X-Session-ID",session);
    // Recognition and paging can proceed while diagnostic recordings are saved.
    esp_http_client_set_header(handle,"X-Recording-Async","1");
    char trigger_header[24];
    snprintf(trigger_header,sizeof(trigger_header),"%lld",(long long)((esp_timer_get_time()-start)/1000));
    esp_http_client_set_header(handle,"X-Trigger-Elapsed-Ms",trigger_header);
    unsigned packets=(prefix+limit)/2;
    char frame_header[16],prefix_header[16];
    snprintf(frame_header,sizeof(frame_header),"%u",packets);
    snprintf(prefix_header,sizeof(prefix_header),"%u",prefix*10);
    esp_http_client_set_header(handle,"X-Audio-Frames",frame_header);
    esp_http_client_set_header(handle,"X-Audio-Preroll-Ms",prefix_header);
    if (automatic) esp_http_client_set_header(handle,"X-Audio-Mode","silence-v1");
    esp_http_client_set_header(handle,"X-Trigger",followup?"followup":model[0]?"wake":"touch");
    if (followup) esp_http_client_set_header(handle,"X-Followup-Page",capture_followup_page);
    if (model[0]) esp_http_client_set_header(handle,"X-Wake-Model",model);
    bool ok=esp_http_client_open(handle,automatic?-1:(int)(packets*644))==ESP_OK;
    // Connect during the cue, then preserve the existing playback exclusion.
    while (ok && audio_clip_busy()) {
        if (esp_timer_get_time()-start>12000000) { audio_stop();ok=false;break; }
        vTaskDelay(pdMS_TO_TICKS(10));
    }
    ok=ok && (followup || audio_message_delivered(cue));
    if (ok && (mic_recording() || audio_is_playing())) ok=false;
    unsigned sequence=0;
    for (;sequence<packets && ok;++sequence) {
        uint8_t packet[644];bool available=false;
        bool finished=false;
        while (ok && !available) {
            portENTER_CRITICAL(&guard);
            bool stop=cancelled || buffer.failed,active=buffer.capturing;
            available=voice_buffer_packet(&buffer,sequence,packet+4);
            portEXIT_CRITICAL(&guard);
            if (!stop && !active && !available && automatic) { finished=true;break; }
            if (stop || (!available && !active) || audio_is_playing() || esp_timer_get_time()-start>18000000) ok=false;
            else if (!available) vTaskDelay(pdMS_TO_TICKS(10));
        }
        if (!ok || finished) break;
        packet[0]=sequence; packet[1]=sequence>>8; packet[2]=sequence>>16; packet[3]=sequence>>24;
        if (automatic) ok=write_all(handle,"284\r\n",5);
        if (ok) ok=write_all(handle,packet,sizeof(packet));
        if (ok && automatic) ok=write_all(handle,"\r\n",2);
        if (ok) { portENTER_CRITICAL(&guard); sent+=640; portEXIT_CRITICAL(&guard); }
    }
    portENTER_CRITICAL(&guard); bool invalid=cancelled || buffer.failed; portEXIT_CRITICAL(&guard);
    ok=ok && !invalid;
    if (ok && automatic) {
        // Explicit end record distinguishes a completed utterance from a
        // truncated connection. Follow with the HTTP chunk terminator.
        uint8_t end[644]={255,255,255,255};
        end[4]=sequence;end[5]=sequence>>8;end[6]=sequence>>16;end[7]=sequence>>24;
        portENTER_CRITICAL(&guard);end[8]=buffer.reason;portEXIT_CRITICAL(&guard);
        ok=write_all(handle,"284\r\n",5) && write_all(handle,end,sizeof(end)) && write_all(handle,"\r\n0\r\n\r\n",7);
    }
    char response[512];
    if (ok) ok=read_json(handle,response,sizeof(response));
    esp_http_client_cleanup(handle);
    return ok;
}
static bool ack(const config_t *cfg,const char *id,const char *status)
{
    char path[100],body[64],response[256];
    snprintf(path,sizeof(path),"pages/%s/ack",id);
    snprintf(body,sizeof(body),"{\"status\":\"%s\"}",status);
    return request(cfg,path,body,response,sizeof(response));
}
static bool playback_cancelled(void)
{
    portENTER_CRITICAL(&guard);
    bool stopped=cancelled;
    portEXIT_CRITICAL(&guard);
    return stopped;
}

// Each authenticated GET continues one logical page at a byte offset. The
// producer can still be speaking the next sentence while the DAC consumes the
// published prefix. There is only one warmup, interruption monitor and ACK pair.
static bool play_buffered(const config_t *cfg,const char *id,bool interruptible)
{
    enum { MAX_BYTES=480000, PREBUFFER=5120 };
    int16_t *pcm=heap_caps_malloc(MAX_BYTES,MALLOC_CAP_SPIRAM|MALLOC_CAP_8BIT);
    if (!pcm) { ack(cfg,id,"failed");return false; }
    unsigned received=0,playback=0;
    bool complete=false,ok=true,monitor=false;
    int64_t start=esp_timer_get_time();
    reply_interrupted=false;
    while (ok && !complete) {
        if (playback_cancelled() || (playback && !audio_clip_busy()) ||
                esp_timer_get_time()-start>24000000) { ok=false;break; }
        char path[96];
        snprintf(path,sizeof(path),"pages/%.32s/parts/%u",id,received);
        esp_http_client_handle_t h=client(cfg,path,HTTP_METHOD_GET);
        ok=h && esp_http_client_open(h,0)==ESP_OK;
        int64_t length=ok?esp_http_client_fetch_headers(h):-1;
        char flag=0;
        ok=ok && esp_http_client_get_status_code(h)==200 && length>=1 &&
           length<=MAX_BYTES-received+1 && (length&1) &&
           esp_http_client_read(h,&flag,1)==1 && (flag==0 || flag==1);
        unsigned left=ok?(unsigned)length-1:0;
        if (ok && flag && received+left<3200) ok=false;
        do {
            if (!ok || playback_cancelled() || esp_timer_get_time()-start>24000000) { ok=false;break; }
            if (left) {
                int n=esp_http_client_read(h,(char *)pcm+received,left>4096?4096:left);
                if (n<=0 || (unsigned)n>left) { ok=false;break; }
                received+=(unsigned)n;
                left-=(unsigned)n;
            }
            complete=flag && !left;
            if (!playback && (received>=PREBUFFER || complete)) {
                if (!ack(cfg,id,"playing") || playback_cancelled()) { ok=false;break; }
                monitor=interruptible && barge_begin();
                playback=audio_play_buffered(pcm,received/2,complete);
                ok=playback!=0;
            } else if (playback) {
                ok=audio_publish_frames(playback,received/2,complete);
            }
        } while (ok && left);
        if (h) esp_http_client_cleanup(h);
        if (ok && length==1 && !complete) vTaskDelay(pdMS_TO_TICKS(20));
    }
    if (playback) {
        if (!ok && audio_clip_busy()) audio_stop();
        while (audio_clip_busy()) vTaskDelay(pdMS_TO_TICKS(10));
    }
    if (monitor) reply_interrupted=barge_end();
    ok=ok && complete && !playback_cancelled() && audio_message_delivered(playback);
    free(pcm);
    bool confirmed=ack(cfg,id,reply_interrupted?"interrupted":ok?"delivered":"failed");
    return ok && confirmed;
}

static bool play_page(const config_t *cfg,const char *id,unsigned length,bool interruptible,bool buffered)
{
    if (!safe_id(id,32,true) || !length || length>480000 || length%2) return false;
    if (mic_recording() || audio_is_playing() || audio_clip_busy()) return false;
    if (buffered) return play_buffered(cfg,id,interruptible);
    char path[100]; snprintf(path,sizeof(path),"pages/%s/audio",id);
    int16_t *pcm=heap_caps_malloc(length,MALLOC_CAP_SPIRAM|MALLOC_CAP_8BIT);
    if (!pcm) return false;
    esp_http_client_handle_t handle=client(cfg,path,HTTP_METHOD_GET);
    bool ok=handle && esp_http_client_open(handle,0)==ESP_OK;
    if (ok) ok=esp_http_client_fetch_headers(handle)==length && esp_http_client_get_status_code(handle)==200;
    unsigned received=0; int64_t start=esp_timer_get_time();
    while (ok && received<length) {
        int count=esp_http_client_read(handle,(char *)pcm+received,length-received>4096?4096:length-received);
        if (count<=0 || esp_timer_get_time()-start>12000000) ok=false;
        else received+=count;
    }
    if (handle) esp_http_client_cleanup(handle);
    portENTER_CRITICAL(&guard); bool stopped=cancelled; portEXIT_CRITICAL(&guard);
    ok=ok && !stopped;
    unsigned playback=0;reply_interrupted=false;
    if (ok) ok=ack(cfg,id,"playing");
    portENTER_CRITICAL(&guard); stopped=cancelled; portEXIT_CRITICAL(&guard);
    bool monitor=ok && !stopped && interruptible && barge_begin();
    if (ok && !stopped) { playback=audio_play_message(pcm,length/2); ok=playback!=0; }
    else ok=false;
    if (ok) {
        while (audio_clip_busy()) vTaskDelay(pdMS_TO_TICKS(25));
        ok=audio_message_delivered(playback);
    }
    if (monitor) reply_interrupted=barge_end();
    free(pcm);
    bool confirmed=ack(cfg,id,reply_interrupted?"interrupted":ok?"delivered":"failed");
    return ok && confirmed;
}
static pair_state_t pair_exchange(void)
{
    if (!wifi_ready()) return PAIR_WIFI;
    // Save the request nonce before sending; re-entering the same code after a
    // power loss recovers the original identity during the code's lifetime.
    nvs_handle_t nvs;
    if (nvs_open("headend",NVS_READWRITE,&nvs)!=ESP_OK) return PAIR_STORAGE;
    esp_err_t saved=nvs_set_blob(nvs,"pair_pending",&pair_request,sizeof(pair_request));
    if (saved==ESP_OK) saved=nvs_commit(nvs);
    nvs_close(nvs);
    if (saved!=ESP_OK) return PAIR_STORAGE;
    char url[140],body[96],response[256];
    snprintf(url,sizeof(url),"%s/api/pairing/claim",pair_request.url);
    snprintf(body,sizeof(body),"{\"code\":\"%s\",\"claim_id\":\"%s\"}",pair_request.code,pair_request.nonce);
    const esp_http_client_config_t options={.url=url,.timeout_ms=4000,.buffer_size=512,
        .buffer_size_tx=512,.disable_auto_redirect=true};
    esp_http_client_handle_t handle=esp_http_client_init(&options);
    if (!handle) return PAIR_NETWORK;
    esp_http_client_set_method(handle,HTTP_METHOD_POST);
    esp_http_client_set_header(handle,"Content-Type","application/json");
    bool ok=esp_http_client_open(handle,strlen(body))==ESP_OK;
    if (ok) ok=write_all(handle,body,strlen(body));
    if (ok) ok=esp_http_client_fetch_headers(handle)>=0;
    int status=ok?esp_http_client_get_status_code(handle):0;
    int count=status==200?esp_http_client_read_response(handle,response,sizeof(response)-1):-1;
    bool complete=esp_http_client_is_complete_data_received(handle);
    esp_http_client_cleanup(handle);
    memset(body,0,sizeof(body));
    if (status==429) return PAIR_LIMIT;
    if (status==400) return PAIR_CODE;
    if (status==409) return PAIR_LIMIT;
    if (count<=0 || count>=(int)sizeof(response)-1 || !complete) return PAIR_NETWORK;
    response[count]=0;
    cJSON *root=cJSON_Parse(response);
    const cJSON *id=cJSON_GetObjectItemCaseSensitive(root,"id"),*token=cJSON_GetObjectItemCaseSensitive(root,"token");
    ok=cJSON_IsString(id) && cJSON_IsString(token) && safe_id(id->valuestring,16,true) && safe_id(token->valuestring,64,false);
    pair_state_t result=PAIR_NETWORK;
    if (ok) result=save_configuration(pair_request.url,id->valuestring,token->valuestring)?PAIR_DONE:PAIR_STORAGE;
    cJSON_Delete(root);memset(response,0,sizeof(response));
    if (result==PAIR_DONE) {
        if (nvs_open("headend",NVS_READWRITE,&nvs)==ESP_OK) {
            nvs_erase_key(nvs,"pair_pending");nvs_commit(nvs);nvs_close(nvs);
        }
        portENTER_CRITICAL(&guard);memset(&pair_request,0,sizeof(pair_request));portEXIT_CRITICAL(&guard);
    }
    return result;
}
bool headend_pair(const char *ip,const char *code)
{
    char url[101];
    bool valid=ip && strlen(ip)<=15 && code && strlen(code)==8;
    if (valid) for (const char *p=code;*p;++p) if (*p<'0' || *p>'9') valid=false;
    snprintf(url,sizeof(url),"http://%.15s:8765",ip?ip:"");
    valid=valid && safe_url(url);
    pair_state_t failure=!valid?PAIR_INVALID:!wifi_ready()?PAIR_WIFI:PAIR_BUSY;
    bool available=valid && wifi_ready() && worker && !intercom_active() && !mic_recording() && !audio_is_playing() && !audio_clip_busy();
    uint8_t random[16];char nonce[33];esp_fill_random(random,sizeof(random));
    for (unsigned i=0;i<sizeof(random);++i) snprintf(nonce+i*2,3,"%02x",random[i]);
    portENTER_CRITICAL(&guard);
    bool idle=!pair_pending && !pair_running;
    bool ok=available && idle && !updating && !requested && !uploading && !buffer.session && !paging && !followup_gate.remaining;
    if (ok) {
        if (strcmp(pair_request.url,url) || strcmp(pair_request.code,code)) {
            snprintf(pair_request.url,sizeof(pair_request.url),"%s",url);
            snprintf(pair_request.code,sizeof(pair_request.code),"%s",code);
            snprintf(pair_request.nonce,sizeof(pair_request.nonce),"%s",nonce);
        }
        pair_pending=true;pair_state=PAIR_WORKING;
    } else if (idle) pair_state=failure;
    portEXIT_CRITICAL(&guard);
    if (ok) xTaskNotifyGive(worker);
    return ok;
}
const char *headend_pair_status(void)
{
    static const char *const messages[]={"Enter address and pairing code","Pairing...","Paired - return Home",
        "Connect Wi-Fi first","Code expired, used or incorrect","Limit reached - wait a minute",
        "No reply - check IP, then retry","Save failed - retry same code","Enter a LAN IP and 8 digits","Speaker busy - try again"};
    portENTER_CRITICAL(&guard);pair_state_t value=pair_state;portEXIT_CRITICAL(&guard);
    return messages[value];
}
bool headend_is_configured(void)
{ portENTER_CRITICAL(&guard);bool value=configured;portEXIT_CRITICAL(&guard);return value; }
void headend_pair_address(char *ip,unsigned size)
{
    char url[101];
    portENTER_CRITICAL(&guard);snprintf(url,sizeof(url),"%s",configured?configuration.url:pair_request.url);portEXIT_CRITICAL(&guard);
    unsigned a,b,c,d;
    if (safe_url(url) && sscanf(url,"http://%u.%u.%u.%u:8765",&a,&b,&c,&d)==4) snprintf(ip,size,"%u.%u.%u.%u",a,b,c,d);
    else if (size) ip[0]=0;
}
static void task(void *unused)
{
    for (;;) {
        portENTER_CRITICAL(&guard);
        bool enroll=pair_pending;
        if (enroll) { pair_pending=false;pair_running=true; }
        portEXIT_CRITICAL(&guard);
        if (enroll) {
            pair_state_t result=pair_exchange();
            portENTER_CRITICAL(&guard);pair_state=result;pair_running=false;portEXIT_CRITICAL(&guard);
            continue;
        }
        config_t cfg; bool paired,start; char model[97];
        portENTER_CRITICAL(&guard);
        cfg=configuration; paired=configured; start=requested; requested=false; uploading=start;
        snprintf(model,sizeof(model),"%s",wake_model);
        portEXIT_CRITICAL(&guard);
        if (start) {
            bool ok=paired && wifi_ready() && upload(&cfg,model);
            portENTER_CRITICAL(&guard);
            bool stopped=cancelled && !buffer.failed;
            uploading=false;voice_buffer_end(&buffer);
            if (ok) ++completed; else if (stopped) ++aborted; else ++failures;
            portEXIT_CRITICAL(&guard);
            set_state(ok?PROCESSING:stopped?READY:ERROR);
        } else if (!paired || !wifi_ready()) set_state(paired?OFFLINE:UNPAIRED);
        else {
            char dismissed[160]="";
            portENTER_CRITICAL(&guard);
            size_t pos=0;
            for (unsigned i=0;i<dismissed_count;++i) {
                int w=snprintf(dismissed+pos,sizeof(dismissed)-pos,"%s%s",i?",":"",dismissed_ids[i]);
                if (w<0 || (size_t)w>=sizeof(dismissed)-pos) break;
                pos+=(size_t)w;
            }
            portEXIT_CRITICAL(&guard);
            char path[440];
            snprintf(path,sizeof(path),"poll?firmware=" ADAM_FIRMWARE_ID "&buffered=1&intercom=1&followup=1&followup_version=2&wake_model=%s&busy=%d%s%s",wake_model_id(),
                     headend_busy() || mic_recording() || audio_is_playing() || audio_clip_busy(),
                     dismissed[0]?"&dismissed=":"",dismissed);
            bool ok=request(&cfg,path,NULL,poll_response,sizeof(poll_response));
            if (!ok) set_state(OFFLINE);
            else {
                cJSON *root=cJSON_Parse(poll_response);
                update_panel(root);
                const cJSON *type=cJSON_GetObjectItemCaseSensitive(root,"type");
                if (cJSON_IsString(type) && !strcmp(type->valuestring,"listen")) headend_start(NULL);
                else if (cJSON_IsString(type) && !strcmp(type->valuestring,"call") && !headend_busy() && !mic_recording()) {
                    const cJSON *id=cJSON_GetObjectItemCaseSensitive(root,"id"),*peer=cJSON_GetObjectItemCaseSensitive(root,"peer_name");
                    if (cJSON_IsString(id) && cJSON_IsString(peer)) {
                        portENTER_CRITICAL(&guard);
                        bool reserve=!updating && !requested && !uploading && !buffer.session && !paging && !pair_pending && !pair_running;
                        if (reserve) paging=true;
                        portEXIT_CRITICAL(&guard);
                        if (reserve) {
                            intercom_start(cfg.url,cfg.unit,cfg.token,id->valuestring,peer->valuestring);
                            portENTER_CRITICAL(&guard);paging=false;portEXIT_CRITICAL(&guard);
                        }
                    }
                }
                else if (cJSON_IsString(type) && !strcmp(type->valuestring,"page")) {
                    const cJSON *id=cJSON_GetObjectItemCaseSensitive(root,"id"),*bytes=cJSON_GetObjectItemCaseSensitive(root,"bytes");
                    if (cJSON_IsString(id) && cJSON_IsNumber(bytes) && bytes->valuedouble>0 && bytes->valuedouble<=480000) {
                        portENTER_CRITICAL(&guard);
                        bool reserve=!updating && !requested && !uploading && !buffer.session && !pair_pending && !pair_running;
                        if (reserve) { followup_gate.remaining=0;paging=true;cancelled=false;state=PAGING; }
                        portEXIT_CRITICAL(&guard);
                        // A wake can arrive while the poll is in flight. Its
                        // capture wins; the server's offer lease will retry.
                        if (reserve) {
                            bool played=play_page(&cfg,id->valuestring,(unsigned)bytes->valuedouble,
                                cJSON_IsTrue(cJSON_GetObjectItemCaseSensitive(root,"interruptible")),
                                cJSON_IsTrue(cJSON_GetObjectItemCaseSensitive(root,"buffered")));
                            portENTER_CRITICAL(&guard); paging=false; if (played) ++pages_done; else if (!reply_interrupted) ++failures; portEXIT_CRITICAL(&guard);
                            const cJSON *follow=cJSON_GetObjectItemCaseSensitive(root,"followup_seconds");
                            portENTER_CRITICAL(&guard);
                            if (played && !cancelled && !requested && !buffer.session && wake_enabled() &&
                                    cJSON_IsNumber(follow) && follow->valueint>=5 && follow->valueint<=12) {
                                snprintf(followup_page,sizeof(followup_page),"%.32s",id->valuestring);
                                voice_buffer_gap(&buffer);
                                voice_followup_arm(&followup_gate,buffer.threshold,follow->valueint);
                            }
                            portEXIT_CRITICAL(&guard);
                            set_state(played || reply_interrupted?READY:ERROR);
                            if (reply_interrupted) headend_start(wake_model_id());
                        }
                    }
                } else if (!headend_busy()) set_state(READY);
                cJSON_Delete(root);
            }
        }
        portENTER_CRITICAL(&guard); stack_min=uxTaskGetStackHighWaterMark(NULL); portEXIT_CRITICAL(&guard);
        // Faster delivery pickup following a question; normal idle polling
        // stays at 1.5 s to avoid multiplying background fleet traffic.
        ulTaskNotifyTake(pdTRUE,pdMS_TO_TICKS((headend_followup_waiting() || (capture_started && esp_timer_get_time()-capture_started<30000000))?250:1500));
    }
}
void headend_init(void)
{
    intercom_init();
    barge_init();
    nvs_handle_t handle;
    if (nvs_open("headend",NVS_READONLY,&handle)==ESP_OK) {
        size_t url=sizeof(configuration.url),unit=sizeof(configuration.unit),token=sizeof(configuration.token);
        configured=nvs_get_str(handle,"url",configuration.url,&url)==ESP_OK &&
            nvs_get_str(handle,"unit",configuration.unit,&unit)==ESP_OK && nvs_get_str(handle,"token",configuration.token,&token)==ESP_OK;
        nvs_close(handle);
        configured=configured && safe_url(configuration.url) && safe_id(configuration.unit,16,true) && safe_id(configuration.token,64,false);
    }
    if (nvs_open("headend",NVS_READONLY,&handle)==ESP_OK) {
        size_t size=sizeof(pair_request);
        if (nvs_get_blob(handle,"pair_pending",&pair_request,&size)!=ESP_OK || size!=sizeof(pair_request)
                || !memchr(pair_request.url,0,sizeof(pair_request.url)) || !safe_url(pair_request.url)
                || pair_request.code[8] || !safe_id(pair_request.code,8,true)
                || pair_request.nonce[32] || !safe_id(pair_request.nonce,32,true)) memset(&pair_request,0,sizeof(pair_request));
        nvs_close(handle);
    }
    state=configured?OFFLINE:UNPAIRED;
    storage=heap_caps_malloc(VOICE_STORAGE_BLOCKS*sizeof(*storage),MALLOC_CAP_SPIRAM|MALLOC_CAP_8BIT);
    if (!storage) { state=ERROR;return; }
    voice_buffer_init(&buffer,storage);
    if (xTaskCreatePinnedToCore(task,"headend",8192,NULL,4,&worker,1)!=pdPASS) {
        free(storage);storage=NULL;state=ERROR;
    }
}
bool headend_configure(const char *url,const char *unit_id,const char *token)
{
    if (!safe_url(url) || !safe_id(unit_id,16,true) || !safe_id(token,64,false) || headend_busy()) return false;
    return save_configuration(url,unit_id,token);
}
static bool save_configuration(const char *url,const char *unit_id,const char *token)
{
    nvs_handle_t handle;
    if (nvs_open("headend",NVS_READWRITE,&handle)!=ESP_OK) return false;
    esp_err_t err=nvs_set_str(handle,"url",url);
    if (err==ESP_OK) err=nvs_set_str(handle,"unit",unit_id);
    if (err==ESP_OK) err=nvs_set_str(handle,"token",token);
    if (err==ESP_OK) err=nvs_commit(handle);
    nvs_close(handle);
    if (err!=ESP_OK) return false;
    portENTER_CRITICAL(&guard);
    snprintf(configuration.url,sizeof(configuration.url),"%s",url);
    snprintf(configuration.unit,sizeof(configuration.unit),"%s",unit_id);
    snprintf(configuration.token,sizeof(configuration.token),"%s",token);
    configured=true; state=OFFLINE;last_contact=0;
    memset(&panel_data,0,sizeof(panel_data));dismissed_count=0;
    portEXIT_CRITICAL(&guard);
    if (worker) xTaskNotifyGive(worker);
    return true;
}
void headend_status(void)
{
    intercom_status();
    barge_status();
    portENTER_CRITICAL(&guard);
    unsigned bytes=sent,errors=failures,done=completed,pages=pages_done,stack=stack_min,cancel_count=aborted;
    bool paired=configured,active=buffer.capturing,bad=buffer.failed;
    unsigned pre=buffer.prefix*10,live=buffer.recorded*10,history=buffer.have*10,gaps=input_gaps;
    unsigned reason=buffer.reason,threshold=buffer.threshold;bool automatic=buffer.automatic;
    portEXIT_CRITICAL(&guard);
    printf("OK headend configured=%d state=%s listening=%d sent_bytes=%u errors=%u completed=%u cancelled=%u pages_delivered=%u queue_failed=%d stack_min=%u wake_model=%s preroll_ms=%u captured_ms=%u history_ms=%u input_gaps=%u buffer_bytes=%u\n",
           paired,headend_state(),active,bytes,errors,done,cancel_count,pages,bad,stack,wake_model_id(),
           pre,live,history,gaps,storage?(unsigned)(VOICE_STORAGE_BLOCKS*sizeof(*storage)):0);
    printf("OK endpoint automatic=%d reason=%u threshold_energy=%u silence_ms=%u max_live_ms=13000\n",automatic,reason,threshold,(unsigned)CONFIG_ADAM_ENDPOINT_SILENCE_MS);
    headend_panel_t p;headend_panel(&p);
    printf("OK panel clock=%d weather=%s temperature=%d units=%c offset=%d age_ms=%lld location=%s llm=%s timers=%u\n",
           p.clock_ready,p.weather_state,p.temperature,p.units?p.units:'F',p.utc_offset,
           p.synced_us?(long long)((esp_timer_get_time()-p.synced_us)/1000):-1LL,p.location,
           p.llm_provider==HEADEND_LLM_GPU?"gpu":p.llm_provider==HEADEND_LLM_PI?"pi":"unknown",
           p.timer_count);
}
void headend_timer_tick(int64_t now)
{
    if (intercom_active()) return;
    if (!space_timer_ringing(now)) {
        next_timer_chime_us=0;
        return;
    }
    if (now<next_timer_chime_us) return;
    if (!headend_listening() && !mic_recording() && !audio_is_playing() && !audio_clip_busy()) {
        audio_play_chime();
        next_timer_chime_us=now+2500000LL;
    }
}
bool headend_selftest(void)
{
    return !headend_busy() && !mic_recording() && !audio_is_playing() &&
        !audio_clip_busy() && voice_buffer_selftest();
}

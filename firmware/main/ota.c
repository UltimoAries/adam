// Short, locally opened update window. A per-window signature authorizes one
// image for this physical speaker. Never write a bootloader or table over Wi-Fi.
#include "ota.h"
#include "ota_key.h"
#include "board.h"
#include "headend.h"
#include "preferences.h"
#include "audio.h"
#include "mic.h"
#include "wake.h"
#include <stdatomic.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include "esp_app_desc.h"
#include "esp_heap_caps.h"
#include "esp_http_server.h"
#include "esp_mac.h"
#include "esp_ota_ops.h"
#include "esp_random.h"
#include "esp_system.h"
#include "esp_timer.h"
#include "freertos/FreeRTOS.h"
#include "freertos/task.h"
#include "mbedtls/pk.h"
#include "mbedtls/sha256.h"

// ESP-IDF links this immediately after the 256-byte application descriptor.
// The uploader and the running image both check the exact board and trust key.
typedef struct {
    char magic[8], board[4];
    uint32_t release;
    uint8_t key[91];
} image_id_t;
_Static_assert(offsetof(image_id_t,key)==16,"ADAM OTA descriptor ABI");
const image_id_t adam_ota_desc __attribute__((section(".rodata_custom_desc"),used)) = {
    "ADAMOTA1", ADAM_BOARD_ID, ADAM_RELEASE, ADAM_PUBLIC_KEY
};

enum { PORT=8766, MAX_IMAGE=0x300000, WINDOW_S=120 };
typedef enum { CLOSED, WAITING, RECEIVING, WRITING, RESTARTING, FAILED } phase_t;
static _Atomic phase_t phase;
static atomic_uint progress;
static httpd_handle_t server;
static char device[13],nonce[33],key_id[65];
static int64_t expires,notice_until;
static const char *notice;
static bool provisioned,trial;
static esp_timer_handle_t watchdog;

static void hex(char *out,const uint8_t *in,size_t length)
{
    const char *digits="0123456789abcdef";
    for (size_t i=0;i<length;++i) {
        *out++=digits[in[i]>>4];
        *out++=digits[in[i]&15];
    }
    *out=0;
}
static bool digest_hex(char *out,const uint8_t *data,size_t length)
{
    uint8_t hash[32];
    if (mbedtls_sha256(data,length,hash,0)) return false;
    hex(out,hash,sizeof(hash));
    return true;
}
static bool paired_and_fresh(void)
{
    headend_panel_t panel;
    headend_panel(&panel);
    return panel.clock_ready && !strcmp(network_state(),"CONNECTED") &&
           esp_timer_get_time()-panel.synced_us<6000000;
}
static void restart_unconfirmed(void *unused)
{
    // The rollback-enabled bootloader abandons a still-pending trial on reset.
    esp_restart();
}
void ota_init(void)
{
    const esp_partition_t *running=esp_ota_get_running_partition();
    esp_ota_img_states_t state;
    if (running && running->subtype!=ESP_PARTITION_SUBTYPE_APP_FACTORY &&
        esp_ota_get_state_partition(running,&state)==ESP_OK && state==ESP_OTA_IMG_PENDING_VERIFY) {
        trial=true;
        esp_timer_create_args_t timer={.callback=restart_unconfirmed,.name="ota-trial"};
        ESP_ERROR_CHECK(esp_timer_create(&timer,&watchdog));
        ESP_ERROR_CHECK(esp_timer_start_once(watchdog,90000000));
    }
    uint8_t mac[6];
    if (esp_read_mac(mac,ESP_MAC_WIFI_STA)!=ESP_OK) return;
    hex(device,mac,sizeof(mac));
#if CONFIG_BOOTLOADER_APP_ROLLBACK_ENABLE
    provisioned=adam_ota_desc.key[0]!=0 &&
        digest_hex(key_id,adam_ota_desc.key,sizeof(adam_ota_desc.key)) &&
        esp_partition_find_first(ESP_PARTITION_TYPE_APP,ESP_PARTITION_SUBTYPE_APP_OTA_0,NULL) &&
        esp_partition_find_first(ESP_PARTITION_TYPE_APP,ESP_PARTITION_SUBTYPE_APP_OTA_1,NULL) &&
        esp_partition_find_first(ESP_PARTITION_TYPE_DATA,ESP_PARTITION_SUBTYPE_DATA_OTA,NULL);
#endif
}

static esp_err_t reject(httpd_req_t *req,const char *status)
{
    httpd_resp_set_status(req,status);
    httpd_resp_sendstr(req,"Update refused");
    return ESP_FAIL; // Discard the connection, including any unread body.
}
static bool open_window(void)
{ return phase==WAITING && esp_timer_get_time()<expires; }
static esp_err_t challenge(httpd_req_t *req)
{
    if (!open_window()) return reject(req,"409 Conflict");
    char json[300];
    snprintf(json,sizeof(json),"{\"protocol\":1,\"board\":\"%s\",\"device\":\"%s\","
        "\"release\":%u,\"key\":\"%s\",\"nonce\":\"%s\"}",
        ADAM_BOARD_ID,device,(unsigned)ADAM_RELEASE,key_id,nonce);
    httpd_resp_set_type(req,"application/json");
    httpd_resp_set_hdr(req,"Cache-Control","no-store");
    return httpd_resp_sendstr(req,json);
}
static bool authorized(httpd_req_t *req,char digest[65])
{
    char encoded[145],message[180];
    uint8_t signature[72],hash[32];
    const char *digits="0123456789abcdef";
    if (httpd_req_get_hdr_value_str(req,"X-Image-SHA256",digest,65)!=ESP_OK ||
        strlen(digest)!=64 || strspn(digest,digits)!=64 ||
        httpd_req_get_hdr_value_str(req,"X-Image-Signature",encoded,sizeof(encoded))!=ESP_OK) return false;
    size_t n=strlen(encoded);
    if (!n || n%2 || strspn(encoded,digits)!=n) return false;
    for (size_t i=0;i<n;i+=2) {
        signature[i/2]=((strchr(digits,encoded[i])-digits)<<4) | (strchr(digits,encoded[i+1])-digits);
    }
    int len=snprintf(message,sizeof(message),"ADAM-OTA-1\n%s\n%s\n%s\n%u\n%s\n",
                     ADAM_BOARD_ID,device,nonce,(unsigned)req->content_len,digest);
    if (len<=0 || len>=(int)sizeof(message) || mbedtls_sha256((uint8_t *)message,len,hash,0)) return false;
    mbedtls_pk_context key;
    mbedtls_pk_init(&key);
    bool ok=mbedtls_pk_parse_public_key(&key,adam_ota_desc.key,sizeof(adam_ota_desc.key))==0 &&
            mbedtls_pk_can_do(&key,MBEDTLS_PK_ECDSA) &&
            mbedtls_pk_verify(&key,MBEDTLS_MD_SHA256,hash,sizeof(hash),signature,n/2)==0;
    mbedtls_pk_free(&key);
    return ok;
}
static bool compatible(const uint8_t *data)
{
    esp_app_desc_t desc;
    image_id_t id;
    memcpy(&desc,data+32,sizeof(desc));
    memcpy(&id,data+32+sizeof(desc),sizeof(id));
    return data[0]==0xe9 && data[12]==9 && data[13]==0 && data[23]==1 &&
        desc.magic_word==ESP_APP_DESC_MAGIC_WORD &&
        !memcmp(desc.project_name,"display_probe",sizeof("display_probe")) &&
        !memcmp(id.magic,adam_ota_desc.magic,sizeof(id.magic)) &&
        !memcmp(id.board,adam_ota_desc.board,sizeof(id.board)) && id.release>=ADAM_RELEASE &&
        !memcmp(id.key,adam_ota_desc.key,sizeof(id.key));
}
static bool idle(void)
{
    headend_panel_t panel;
    headend_panel(&panel);
    return !panel.timer_count && !audio_is_playing() && !audio_clip_busy() && !mic_recording();
}
static bool install(const uint8_t *image,size_t length)
{
    const esp_partition_t *slot=esp_ota_get_next_update_partition(NULL);
    if (!slot || slot==esp_ota_get_running_partition() || length>slot->size ||
        (slot->subtype!=ESP_PARTITION_SUBTYPE_APP_OTA_0 &&
         slot->subtype!=ESP_PARTITION_SUBTYPE_APP_OTA_1)) return false;
    esp_ota_handle_t handle;
    if (esp_ota_begin(slot,OTA_WITH_SEQUENTIAL_WRITES,&handle)!=ESP_OK) return false;
    // Flash operations temporarily suspend the PSRAM cache. Pass only internal RAM.
    uint8_t *chunk=heap_caps_malloc(4096,MALLOC_CAP_INTERNAL|MALLOC_CAP_8BIT);
    bool ok=chunk!=NULL;
    for (size_t pos=0;ok && pos<length;pos+=4096) {
        size_t count=length-pos<4096?length-pos:4096;
        memcpy(chunk,image+pos,count);
        ok=esp_ota_write(handle,chunk,count)==ESP_OK;
        progress=(pos+count)*100/length;
        if ((pos&0xffff)==0) vTaskDelay(1);
    }
    free(chunk);
    if (!ok) { esp_ota_abort(handle);return false; }
    return esp_ota_end(handle)==ESP_OK && idle() && paired_and_fresh() &&
           esp_ota_set_boot_partition(slot)==ESP_OK;
}
static esp_err_t upload(httpd_req_t *req)
{
    if (!open_window() || !idle()) return reject(req,"409 Conflict");
    size_t size=req->content_len;
    if (size<4096 || size>MAX_IMAGE) return reject(req,"413 Content Too Large");
    char digest[65],actual[65];
    if (!authorized(req,digest)) return reject(req,"403 Forbidden");
    phase_t expected=WAITING;
    if (!open_window() || !atomic_compare_exchange_strong(&phase,&expected,RECEIVING))
        return reject(req,"409 Conflict");
    // Consume the challenge even on disconnect. Nothing is erased until the
    // complete, bounded body matches the signed digest and local descriptor.
    uint8_t *image=heap_caps_malloc(size,MALLOC_CAP_SPIRAM|MALLOC_CAP_8BIT);
    int64_t deadline=esp_timer_get_time()+60000000;
    size_t count=0;
    while (image && count<size && esp_timer_get_time()<deadline) {
        int n=httpd_req_recv(req,(char *)image+count,size-count>4096?4096:size-count);
        if (n<=0) break;
        count+=(size_t)n;
        progress=count*100/size;
    }
    bool ok=image && count==size && digest_hex(actual,image,size) && !strcmp(actual,digest) &&
        compatible(image) && idle() && paired_and_fresh();
    if (ok) {
        progress=0;
        phase=WRITING;
        ok=install(image,size);
    }
    free(image);
    if (!ok) {
        phase=FAILED;
        return reject(req,"422 Unprocessable Content");
    }
    char result[128];
    snprintf(result,sizeof(result),"{\"restarting\":true,\"sha256\":\"%s\"}",actual);
    httpd_resp_set_type(req,"application/json");
    esp_err_t sent=httpd_resp_sendstr(req,result);
    phase=RESTARTING;
    return sent;
}

static bool show(const char *text)
{
    notice=text;
    notice_until=esp_timer_get_time()+5000000;
    return false;
}
bool ota_open(void)
{
    if (server || trial) return false;
    if (!provisioned) return show("USB setup needed");
    if (!headend_reserve_update()) return show("Busy or offline");
    uint8_t random[16];
    esp_fill_random(random,sizeof(random));
    hex(nonce,random,sizeof(random));
    expires=esp_timer_get_time()+WINDOW_S*1000000LL;
    progress=0;
    notice=NULL;
    httpd_config_t config=HTTPD_DEFAULT_CONFIG();
    config.server_port=PORT;
    config.max_open_sockets=2;
    config.stack_size=10240;
    config.recv_wait_timeout=3;
    config.send_wait_timeout=3;
    config.lru_purge_enable=true;
    httpd_uri_t get={.uri="/ota",.method=HTTP_GET,.handler=challenge};
    httpd_uri_t post={.uri="/ota",.method=HTTP_POST,.handler=upload};
    if (httpd_start(&server,&config)!=ESP_OK ||
        httpd_register_uri_handler(server,&get)!=ESP_OK ||
        httpd_register_uri_handler(server,&post)!=ESP_OK) {
        if (server) httpd_stop(server);
        server=NULL;
        headend_release_update();
        return show("Cannot start OTA");
    }
    phase=WAITING;
    return true;
}
void ota_cancel(void)
{
    phase_t expected=WAITING;
    atomic_compare_exchange_strong(&phase,&expected,CLOSED);
    if (phase==CLOSED) notice=NULL;
}
void ota_tick(int64_t now,bool peripherals_ready)
{
    if (trial && now>10000000 && provisioned && peripherals_ready && audio_is_ready() &&
        mic_ready() && strcmp(wake_model_id(),"unavailable") && paired_and_fresh()) {
        if (esp_ota_mark_app_valid_cancel_rollback()==ESP_OK) {
            esp_timer_stop(watchdog);
            esp_timer_delete(watchdog);
            trial=false;
            show("Update verified");
        }
    }
    if (notice && now>=notice_until) notice=NULL;
    if (!server) return;
    if (phase==WAITING && (now>=expires || !idle() || !paired_and_fresh())) ota_cancel();
    phase_t state=phase;
    if (state==RESTARTING) {
        vTaskDelay(pdMS_TO_TICKS(350));
        esp_restart();
    }
    if (state==CLOSED || state==FAILED) {
        httpd_stop(server);
        server=NULL;
        phase=CLOSED;
        headend_release_update();
        if (state==FAILED) show("Update failed");
    }
}
bool ota_visible(void) { return server || notice || trial; }
bool ota_waiting(void) { return phase==WAITING; }
const char *ota_device(void) { return device; }
unsigned ota_progress(void) { return progress; }
unsigned ota_seconds(void)
{
    int64_t left=expires-esp_timer_get_time();
    return left>0?(unsigned)((left+999999)/1000000):0;
}
const char *ota_message(void)
{
    static const char *const messages[]={"Idle","Ready to update","Receiving","Installing","Restarting","Update failed"};
    return trial?"Checking startup":notice?notice:messages[phase];
}
void ota_status(void)
{
    printf("OK ota firmware=" ADAM_FIRMWARE_ID " enabled=%d device=%s slot=%s trial=%d waiting=%d progress=%u state=%s\n",
        provisioned,device,esp_ota_get_running_partition()->label,trial,ota_waiting(),ota_progress(),ota_message());
}

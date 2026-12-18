'use strict';
(() => {
  const $ = id => document.getElementById(id), roles = {admin:'Administrator', controller:'Controller', viewer:'Viewer'};
  $('signIn').querySelector('a').href='/?next='+encodeURIComponent(location.pathname);
  let me, selected, users = [], busy = false;
  const node = (tag, text, cls) => {const n=document.createElement(tag);n.textContent=text;if(cls)n.className=cls;return n;};
  function notice(text) {$('notice').textContent=text;$('notice').hidden=!text;}
  async function api(path, method='GET', body) {
    const response=await fetch(path,{method,headers:body?{'Content-Type':'application/json'}:{},body:body?JSON.stringify(body):undefined});
    if(response.status===401){$('accountContent').hidden=true;$('userList').replaceChildren();$('ownSessions').replaceChildren();location.replace('/?next=%2Faccount');throw new Error('Sign in again.');}
    const value=await response.json();if(!response.ok)throw new Error(typeof value.detail==='string'?value.detail:'Check the fields and try again.');return value;
  }
  function run(fn) {return async event => {event?.preventDefault();if(busy)return;busy=true;document.querySelectorAll('button').forEach(b=>b.disabled=true);try{await fn();}catch(e){notice(e.message);}finally{busy=false;document.querySelectorAll('button').forEach(b=>b.disabled=false);}};}
  function sessionList(host, sessions, prefix) {
    host.replaceChildren();
    if(!sessions.length){host.append(node('p','No active sessions.'));return;}
    for(const session of sessions){
      const row=node('div','', 'session-row'),details=node('div','');
      const agent=session.agent||'',browser=/Edg/.test(agent)?'Edge':/Firefox/.test(agent)?'Firefox':/Chrome|CriOS/.test(agent)?'Chrome':/Safari/.test(agent)?'Safari':'Browser';
      const platform=/Android/.test(agent)?'Android':/iPhone|iPad/.test(agent)?'iPhone / iPad':/Windows/.test(agent)?'Windows':/Macintosh/.test(agent)?'Mac':/Linux/.test(agent)?'Linux':'device';
      details.append(node('strong',session.current?'This device':browser+' on '+platform),node('p',session.wall_display?'Wall display (map only)':session.current?browser+' on '+platform:'Signed in to ADAM'),node('small','Last active: '+(session.last_seen?new Date(session.last_seen*1000).toLocaleString():'before this update')));
      details.append(node('p',session.expires===0?'Stays signed in until signed out':`Expires: ${new Date(session.expires*1000).toLocaleString()}`));
      const button=node('button','Sign out');button.onclick=run(async()=>{await api(prefix+'/'+session.id,'DELETE');if(session.current){location.replace('/');return;}await load();if(selected)await selectUser(selected.id);notice('Session signed out.');});
      row.append(details,button);host.append(row);
    }
  }
  async function load() {
    const data=await api('/api/account');me=data.user;
    $('identity').textContent=me.username+' · '+roles[me.role];$('logout').hidden=false;$('signIn').hidden=true;$('accountContent').hidden=false;
    $('adminPanel').hidden=me.role!=='admin'||me.must_change_password||location.pathname!=='/users';
    $('passwordPanel').hidden=!$('adminPanel').hidden;$('ownSessionPanel').hidden=!$('adminPanel').hidden;
    $('pageTitle').textContent=$('adminPanel').hidden?'My account.':'Users & access.';
    if(me.must_change_password)$('passwordHelp').textContent='Choose your own password before using ADAM. Enter the temporary password you were given as your current password.';
    sessionList($('ownSessions'),data.sessions,'/api/account/sessions');
    if(!$('adminPanel').hidden){users=(await api('/api/users')).users;renderUsers();}
  }
  function renderUsers(){
    $('userList').replaceChildren();
    for(const user of users){const row=node('div','', 'user-row'),detail=node('div',''),button=node('button','Manage');button.dataset.userId=user.id;
      detail.append(node('strong',user.username+(user.id===me.id?' (you)':'')),node('p',roles[user.role]+' · '+(user.enabled?'Enabled':'Disabled')+(user.must_change_password?' · Password change required':'')));
      button.onclick=run(()=>selectUser(user.id));row.append(detail,button);$('userList').append(row);}
  }
  async function selectUser(id){
    selected=users.find(u=>u.id===id);if(!selected){$('editPanel').hidden=true;return;}
    $('editPanel').hidden=false;$('editTitle').textContent='Manage '+selected.username;$('editUsername').value=selected.username;$('editRole').value=selected.role;$('editEnabled').checked=selected.enabled;
    $('editStaySignedIn').checked=!!selected.stay_signed_in;
    const own=me.id===selected.id;$('editRole').disabled=own;$('editEnabled').disabled=own;$('resetForm').hidden=own;$('deleteUser').hidden=own;$('resetPassword').value='';
    sessionList($('memberSessions'),(await api('/api/users/'+id+'/sessions')).sessions,'/api/users/'+id+'/sessions');
  }
  $('passwordForm').onsubmit=run(async()=>{
    if($('newPassword').value!==$('confirmPassword').value)throw new Error('The new passwords do not match.');
    await api('/api/account/password','POST',{current_password:$('currentPassword').value,password:$('newPassword').value});$('passwordForm').reset();location.replace('/?passwordChanged=1');
  });
  $('createForm').onsubmit=run(async()=>{
    const user=await api('/api/users','POST',{username:$('createUsername').value,password:$('createPassword').value,role:$('createRole').value});
    $('createForm').reset();$('createPassword').type='password';await load();await selectUser(user.id);notice('Account created for '+user.username+'. Share their username, temporary password, and this ADAM address privately.');
  });
  $('showCreatePassword').onchange=()=>{$('createPassword').type=$('showCreatePassword').checked?'text':'password';};
  $('editForm').onsubmit=run(async()=>{const id=selected.id;await api('/api/users/'+id,'PATCH',{username:$('editUsername').value,role:$('editRole').value,enabled:$('editEnabled').checked,stay_signed_in:$('editStaySignedIn').checked});await load();await selectUser(id);notice('Account saved.');});
  $('resetForm').onsubmit=run(async()=>{await api('/api/users/'+selected.id+'/password','POST',{password:$('resetPassword').value});$('resetForm').reset();await load();await selectUser(selected.id);notice('Temporary password saved. Existing sessions were signed out.');});
  $('deleteUser').onclick=run(async()=>{if(!confirm('Delete '+selected.username+' and sign out all their sessions?'))return;await api('/api/users/'+selected.id,'DELETE');selected=null;$('editPanel').hidden=true;await load();notice('Account deleted.');});
  $('revokeAll').onclick=run(async()=>{if(!confirm('Sign out all sessions for '+selected.username+'?'))return;await api('/api/users/'+selected.id+'/sessions','DELETE');await load();await selectUser(selected.id);notice('All sessions signed out.');});
  $('logout').onclick=run(async()=>{await api('/api/auth/logout','POST');location.replace('/');});
  fetch('/api/auth/status').then(r=>r.json()).then(auth=>{if(!auth.authenticated){$('signIn').hidden=false;$('identity').textContent='Sign in to manage your account.';}else return load();}).catch(e=>notice(e.message));
})();

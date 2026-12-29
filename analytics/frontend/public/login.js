'use strict';
const form=document.getElementById('loginForm');
const username=document.getElementById('username');
const password=document.getElementById('password');
const reveal=document.getElementById('reveal');
const error=document.getElementById('loginError');
const submit=document.getElementById('submitBtn');
const buttonText=document.getElementById('buttonText');

// The default credential is never accepted by the dashboard gateway.
fetch('/auth/setup-state',{cache:'no-store',credentials:'same-origin'}).then(response=>response.ok?response.json():null).then(state=>{
  if(state?.required===true){
    form.hidden=true;
    document.getElementById('initialSetupNotice').hidden=false;
  }
}).catch(()=>{});

// A direct login URL in a new tab need not demand credentials again.
fetch('/auth/session',{cache:'no-store',credentials:'same-origin'}).then(response=>{
  if(response.status===204)location.replace('/');
}).catch(()=>{});

reveal.addEventListener('click',()=>{
  const visible=password.type==='password';
  password.type=visible?'text':'password';
  reveal.setAttribute('aria-pressed',String(visible));
  reveal.setAttribute('aria-label',visible?'Hide password':'Show password');
  password.focus();
});

form.addEventListener('submit',async e=>{
  e.preventDefault();
  error.hidden=true;
  submit.disabled=true;
  buttonText.textContent='Signing in…';
  let message='Unable to sign in. Please try again.';
  try {
    const response=await fetch('/auth/login',{
      method:'POST',credentials:'same-origin',cache:'no-store',
      headers:{'Content-Type':'application/json'},
      body:JSON.stringify({username:username.value,password:password.value})
    });
    password.value='';
    password.type='password';
    reveal.setAttribute('aria-pressed','false');
    reveal.setAttribute('aria-label','Show password');
    if(response.status===204){location.replace('/');return}
    if(response.status===429)message='Too many attempts. Please wait a minute.';
    else if(response.status===401)message='Incorrect username or password.';
    else if(response.status===423){form.hidden=true;document.getElementById('initialSetupNotice').hidden=false;return}
    else if(response.status===403)message='Open your secured HTTPS address or local SSH tunnel.';
  }catch{password.value='';}
  error.textContent=message;
  error.hidden=false;
  submit.disabled=false;
  buttonText.textContent='Sign in';
  password.focus();
});

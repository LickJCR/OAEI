function connect(options) {
  'use strict';
  let {key, path, n} = options;
  // The application sees an opaque, expiring handle. Never submit to a URL
  // selected from a saved connection or a different application's form.
  document.currentScript.remove();
  history.replaceState(null, '', path);
  if (n === 14) {
    sessionStorage.setItem('abv_admin_api_key', key);
    return;
  }
  // CPAMP omits credentials on its native key-authenticated API calls.
  // Preserve its headers and payload, but include the gateway's HttpOnly
  // session for this exact origin and path. Never attach it cross-origin.
  if (n === 3) {
    const original = window.fetch.bind(window);
    window.fetch = (resource, init) => {
      const url = new URL(resource instanceof Request ? resource.url : resource, location.href);
      if (url.origin === location.origin && url.pathname.startsWith('/console/api/')) {
        return original(resource, {...init, credentials:'same-origin'});
      }
      return original(resource, init);
    };
  }
  let until;
  const set = Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, 'value').set;
  function update(input, value) {
    set.call(input, value);
    input.dispatchEvent(new Event('input', {bubbles: true}));
    input.dispatchEvent(new Event('change', {bubbles: true}));
  }
  function attempt() {
    if (Date.now() >= until || location.pathname !== path.split('#')[0]) return;
    const fields = [...document.querySelectorAll('input[type=password]')]
      .filter(x => x.offsetHeight && !x.disabled);
    if (fields.length !== 1) return setTimeout(attempt, 140);
    if ([1, 2, 6, 8].includes(n) && !location.hash.startsWith('#/login')) return;
    if (n === 5 && !location.hash.startsWith('#/admin/connect')) return;
    const password = fields[0];
    if (n === 3 && password.id !== 'console-admin-key') return;
    if (password.value && !password.value.startsWith('oa1_')) return;
    const scope = password.form || password.closest('[role=dialog]') || document.body;
    if (password.form && new URL(password.form.action).origin !== location.origin) return;
    // Several clients let the user override the management server.
    for (const input of scope.querySelectorAll('input[type=url],input[type=text]')) {
      if (/^https?:\/\//i.test(input.value)) update(input, location.origin);
    }
    const submit = scope.querySelector('button[type=submit]') ||
      [...scope.querySelectorAll('button')].find(b =>
        /^(login|log in|sign in|connect|登录|登入|连接|連接|登錄)$/i.test(b.innerText.trim()));
    if (!submit && !password.form) return setTimeout(attempt, 150);
    password.autocomplete = 'off';
    if (password.form) password.form.autocomplete = 'off';
    update(password, key);
    key = '';
    setTimeout(() => {
      if (!password.isConnected || !password.value.startsWith('oa1_')) return;
      if (submit && !submit.disabled) submit.click();
      else if (password.form) password.form.requestSubmit();
    }, 120);
  }
  // Module downloads can take longer than a minute on a cold connection.
  // Only start the form timeout when the browser has run deferred scripts.
  window.addEventListener('DOMContentLoaded', () => {
    until = Date.now() + 120000;
    setTimeout(attempt, 120);
  }, {once: true});
}

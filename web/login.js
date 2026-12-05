import { returnPath, signIn, signedIn } from './local-entry.js';

const form = document.getElementById('login-form');
const username = document.getElementById('username');
const error = document.getElementById('login-error');

if (signedIn()) location.replace(returnPath());

username.addEventListener('input', () => {
  error.textContent = '';
  username.removeAttribute('aria-invalid');
});

form.addEventListener('submit', (event) => {
  event.preventDefault();
  try {
    if (!signIn(username.value)) {
      error.textContent = '请输入用户名 admin';
      username.setAttribute('aria-invalid', 'true');
      username.focus();
      return;
    }
    location.replace(returnPath());
  } catch {
    error.textContent = '请允许浏览器保存本站的登录状态后重试。';
  }
});

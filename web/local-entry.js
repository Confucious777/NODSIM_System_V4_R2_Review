const sessionKey = 'nodsim.local.entry';

export function signedIn() {
  try {
    return localStorage.getItem(sessionKey) === 'admin';
  } catch {
    return false;
  }
}

export function signIn(username) {
  if (username.trim() !== 'admin') return false;
  localStorage.setItem(sessionKey, 'admin');
  return true;
}

export function signOut() {
  localStorage.removeItem(sessionKey);
  location.replace('/login.html');
}

export function returnPath() {
  const next = new URLSearchParams(location.search).get('next');
  if (next) {
    try {
      const target = new URL(next, location.origin);
      if (target.origin === location.origin && ['/', '/result.html'].includes(target.pathname)) {
        return target.pathname + target.search + target.hash;
      }
    } catch {
      // An invalid destination falls back to the project overview.
    }
  }
  return '/#overview';
}

export function enterWorkspace() {
  if (!signedIn()) {
    document.body.classList.add('workspace-pending');
    const next = location.pathname + location.search + location.hash;
    location.replace('/login.html?next=' + encodeURIComponent(next));
    return false;
  }
  const checkSession = () => {
    if (!signedIn()) {
      document.body.classList.add('workspace-pending');
      const next = location.pathname + location.search + location.hash;
      location.replace('/login.html?next=' + encodeURIComponent(next));
    }
  };
  window.addEventListener('pageshow', checkSession);
  window.addEventListener('storage', (event) => {
    if (event.key === sessionKey || event.key === null) checkSession();
  });
  document.body.classList.remove('workspace-pending');
  return true;
}

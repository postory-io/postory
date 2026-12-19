// Next announces navigation before the new route commits. A delayed save can
// therefore respect a link the user already clicked while its page still loads.
const listeners = new Set<(pathname: string) => void>();

export function onRouterTransitionStart(href: string) {
  for (const listener of listeners) listener(new URL(href, window.location.href).pathname);
}

export function subscribeToRouterDestination(listener: (pathname: string) => void) {
  listeners.add(listener);
  return () => listeners.delete(listener);
}

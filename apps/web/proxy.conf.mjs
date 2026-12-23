/** The development server sends API requests to the API, as nginx does in production. */
export default {
  '/api': {
    target: 'http://api:8000',
    configure: hideSearchWords,
  },
};

/**
 * When the API does not answer, Vite logs the address of the request. The query string holds the
 * owner's search words, so it is removed first: this handler runs before Vite's own.
 */
function hideSearchWords(proxy) {
  proxy.on('error', (_error, request) => {
    request.url = request.url.split('?')[0];
  });
}

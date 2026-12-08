// Runs synchronously in <head> so the saved or system theme applies before first paint.
(function () {
    'use strict';
    var theme = null;
    try {
        theme = localStorage.getItem('cdf-theme');
    } catch (_) { /* storage unavailable */ }
    if (theme !== 'light' && theme !== 'dark') {
        theme = window.matchMedia && window.matchMedia('(prefers-color-scheme: dark)').matches ? 'dark' : 'light';
    }
    document.documentElement.setAttribute('data-theme', theme);
})();

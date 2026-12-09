'use strict';

/*
 * Court Data Fetcher - frontend
 * Sections: utilities · API client · UI primitives (icons, toasts, theme, drawer, modals)
 *           · data (case types, stats, history) · CAPTCHA · search & results · boot
 *
 * All data comes from the backend, which queries the Delhi High Court website. There is no
 * demo/fallback data: failures are shown to the user and logged to the console.
 * All server-provided values are escaped before they reach innerHTML (strict CSP, no inline JS).
 */
(function () {
    const $ = (sel, root = document) => root.querySelector(sel);
    const $$ = (sel, root = document) => Array.from(root.querySelectorAll(sel));
    const prefersReducedMotion = () =>
        window.matchMedia && window.matchMedia('(prefers-reduced-motion: reduce)').matches;

    const MIN_YEAR = 1950;
    const CURRENT_YEAR = new Date().getFullYear();

    // ---------------------------------------------------------------- utilities

    function escapeHtml(value) {
        return String(value ?? '')
            .replace(/&/g, '&amp;')
            .replace(/</g, '&lt;')
            .replace(/>/g, '&gt;')
            .replace(/"/g, '&quot;')
            .replace(/'/g, '&#39;');
    }

    // Only same-origin paths or http(s) URLs may be used as hrefs.
    function safeUrl(value) {
        const url = String(value ?? '');
        if (url.startsWith('/') && !url.startsWith('//')) return url;
        try {
            const parsed = new URL(url);
            if (parsed.protocol === 'http:' || parsed.protocol === 'https:') return parsed.href;
        } catch (_) { /* not a URL */ }
        return '#';
    }

    function relativeTime(iso) {
        const date = new Date(iso);
        if (Number.isNaN(date.getTime())) return '';
        const diff = (Date.now() - date.getTime()) / 1000;
        if (diff < 45) return 'just now';
        const rtf = new Intl.RelativeTimeFormat(undefined, { numeric: 'auto' });
        const units = [['year', 31536000], ['month', 2592000], ['day', 86400], ['hour', 3600], ['minute', 60]];
        for (const [unit, seconds] of units) {
            if (diff >= seconds) return rtf.format(-Math.round(diff / seconds), unit);
        }
        return 'just now';
    }

    function hostOf(url) {
        try { return new URL(url).host; } catch (_) { return 'the court website'; }
    }

    // --------------------------------------------------------------- API client

    class ApiError extends Error {
        constructor(message, { status = 0, code = '', details = [] } = {}) {
            super(message);
            this.status = status;
            this.code = code;
            this.details = details;
        }
    }

    /** Fetch JSON from the backend. Resolves with the body on success, throws ApiError otherwise. */
    async function api(url, options = {}) {
        let response;
        try {
            response = await fetch(url, {
                ...options,
                headers: { Accept: 'application/json', ...(options.body ? { 'Content-Type': 'application/json' } : {}) },
            });
        } catch (err) {
            console.error(`[api] ${options.method || 'GET'} ${url} network error`, err);
            throw new ApiError('Could not reach the server. Check your connection and try again.', { code: 'network' });
        }
        let body = null;
        try {
            body = await response.json();
        } catch (_) { /* non-JSON response */ }
        if (!response.ok || !body || body.success === false) {
            const message = (body && body.error) || `Unexpected response from the server (HTTP ${response.status}).`;
            const err = new ApiError(message, {
                status: response.status,
                code: (body && body.code) || '',
                details: (body && body.details) || [],
            });
            console.error(`[api] ${options.method || 'GET'} ${url} -> ${response.status}`, body || '(no body)');
            throw err;
        }
        return body;
    }

    // --------------------------------------------------------------- UI primitives

    function icon(name, cls = '') {
        return `<svg class="icon ${cls}" aria-hidden="true"><use href="#i-${name}"/></svg>`;
    }

    function stateBlock({ iconName, title, text, tone = '', action = '' }) {
        return `
            <div class="state ${tone ? 'state--' + tone : ''} enter">
                <div class="state__art" aria-hidden="true">${icon(iconName)}</div>
                <h3 class="state__title">${escapeHtml(title)}</h3>
                <p class="state__text">${escapeHtml(text)}</p>
                ${action}
            </div>`;
    }

    // Toasts -------------------------------------------------------------------
    const TOAST_ICONS = { success: 'check-circle', error: 'x-circle', info: 'info' };

    function toast(title, message = '', type = 'info', timeout = 5000) {
        const el = document.createElement('div');
        el.className = `toast toast--${type}`;
        el.setAttribute('role', type === 'error' ? 'alert' : 'status');
        el.innerHTML = `
            <span class="toast__icon">${icon(TOAST_ICONS[type] || 'info')}</span>
            <div>
                <div class="toast__title">${escapeHtml(title)}</div>
                ${message ? `<div class="toast__msg">${escapeHtml(message)}</div>` : ''}
            </div>
            <button class="icon-btn toast__close" type="button" aria-label="Dismiss notification">${icon('x')}</button>`;

        const container = $('#toasts');
        while (container.children.length >= 3) container.firstElementChild.remove();
        container.appendChild(el);

        let timer;
        const dismiss = () => {
            clearTimeout(timer);
            if (prefersReducedMotion()) return el.remove();
            el.classList.add('is-leaving');
            el.addEventListener('animationend', () => el.remove(), { once: true });
        };
        const arm = () => { timer = setTimeout(dismiss, timeout); };
        el.querySelector('.toast__close').addEventListener('click', dismiss);
        el.addEventListener('mouseenter', () => clearTimeout(timer));
        el.addEventListener('mouseleave', arm);
        arm();
    }

    // Theme --------------------------------------------------------------------
    function initTheme() {
        const toggle = $('#themeToggle');
        const sync = () => {
            const dark = document.documentElement.getAttribute('data-theme') === 'dark';
            toggle.setAttribute('aria-label', dark ? 'Switch to light theme' : 'Switch to dark theme');
            toggle.title = toggle.getAttribute('aria-label');
        };
        toggle.addEventListener('click', () => {
            const next = document.documentElement.getAttribute('data-theme') === 'dark' ? 'light' : 'dark';
            document.documentElement.setAttribute('data-theme', next);
            try { localStorage.setItem('cdf-theme', next); } catch (_) { /* ignore */ }
            sync();
        });
        sync();
    }

    // Navbar: scrolled state + active section ------------------------------------
    function initNavbar() {
        const navbar = $('#navbar');
        const onScroll = () => navbar.classList.toggle('is-scrolled', window.scrollY > 8);
        window.addEventListener('scroll', onScroll, { passive: true });
        onScroll();

        if (!('IntersectionObserver' in window)) return;
        const links = $$('.nav__link[href^="#"]');
        const observer = new IntersectionObserver((entries) => {
            entries.forEach((entry) => {
                if (!entry.isIntersecting) return;
                links.forEach((link) => {
                    const active = link.getAttribute('href') === `#${entry.target.id}`;
                    link.classList.toggle('is-active', active);
                    if (active) link.setAttribute('aria-current', 'true');
                    else link.removeAttribute('aria-current');
                });
            });
        }, { rootMargin: '-45% 0px -50% 0px' });
        ['search', 'dashboard', 'history'].forEach((id) => observer.observe(document.getElementById(id)));
    }

    // Mobile drawer --------------------------------------------------------------
    function initDrawer() {
        const toggle = $('#menuToggle');
        const drawer = $('#mobileDrawer');
        const backdrop = $('#drawerBackdrop');

        const setOpen = (open, { restoreFocus = true } = {}) => {
            drawer.hidden = !open;
            backdrop.hidden = !open;
            toggle.setAttribute('aria-expanded', String(open));
            toggle.setAttribute('aria-label', open ? 'Close menu' : 'Open menu');
            if (open) $('.drawer__link', drawer).focus();
            else if (restoreFocus) toggle.focus();
        };

        toggle.addEventListener('click', () => setOpen(drawer.hidden));
        backdrop.addEventListener('click', () => setOpen(false));
        drawer.addEventListener('click', (e) => {
            if (e.target.closest('.drawer__link')) setOpen(false, { restoreFocus: false });
        });
        document.addEventListener('keydown', (e) => {
            if (e.key === 'Escape' && !drawer.hidden) setOpen(false);
        });
        window.matchMedia('(min-width: 861px)').addEventListener('change', (e) => {
            if (e.matches && !drawer.hidden) setOpen(false, { restoreFocus: false });
        });
    }

    // Modals ---------------------------------------------------------------------
    function openDialog(dialog) {
        if (typeof dialog.showModal === 'function') dialog.showModal();
        else dialog.setAttribute('open', '');
    }

    function closeOnBackdrop(dialog) {
        dialog.addEventListener('click', (e) => {
            // Only clicks on the ::backdrop target the <dialog> itself. Keyboard-activated
            // buttons report clientX/Y of 0, so coordinates alone can't be trusted.
            if (e.target !== dialog) return;
            const r = dialog.getBoundingClientRect();
            const inside = e.clientX >= r.left && e.clientX <= r.right && e.clientY >= r.top && e.clientY <= r.bottom;
            if (!inside) dialog.close();
        });
    }

    function initModal() {
        const modal = $('#aboutModal');
        let opener = null;
        document.addEventListener('click', (e) => {
            const open = e.target.closest('[data-open-about]');
            if (open) {
                opener = open;
                openDialog(modal);
                return;
            }
            if (e.target.closest('[data-close-modal]')) modal.close();
        });
        closeOnBackdrop(modal);
        modal.addEventListener('close', () => {
            if (opener && document.contains(opener) && opener.offsetParent !== null) opener.focus();
        });
    }

    /** Promise-based confirm dialog. Resolves true if the user confirms. */
    function confirmDialog({ title, text, confirmLabel = 'Delete' }) {
        const dialog = $('#confirmModal');
        $('#confirmTitle').textContent = title;
        $('#confirmText').textContent = text;
        $('[data-confirm="ok"]', dialog).textContent = confirmLabel;
        const opener = document.activeElement;
        return new Promise((resolve) => {
            const onClick = (e) => {
                const btn = e.target.closest('[data-confirm]');
                if (btn) dialog.close(btn.dataset.confirm);
            };
            dialog.addEventListener('click', onClick);
            dialog.addEventListener('close', () => {
                dialog.removeEventListener('click', onClick);
                if (opener && document.contains(opener)) opener.focus();
                resolve(dialog.returnValue === 'ok');
            }, { once: true });
            dialog.returnValue = '';
            openDialog(dialog);
            $('[data-confirm="cancel"]', dialog).focus();
        });
    }

    function initSearchShortcuts() {
        document.addEventListener('click', (e) => {
            const link = e.target.closest('[data-focus-search]');
            if (!link) return;
            e.preventDefault();
            $('#search').scrollIntoView({ behavior: prefersReducedMotion() ? 'auto' : 'smooth' });
            setTimeout(() => $('#caseType').focus({ preventScroll: true }), prefersReducedMotion() ? 0 : 350);
            history.replaceState(null, '', '#search');
        });
    }

    // -------------------------------------------------------------------- data

    async function loadSource() {
        try {
            const health = await api('/health');
            const badge = $('#modeBadgeNav');
            badge.innerHTML = `${icon('activity')} Live · ${escapeHtml(hostOf(health.source_url))}`;
            badge.classList.remove('hidden');
        } catch (_) { /* non-essential; logged by api() */ }
    }

    async function loadCaseTypes() {
        const select = $('#caseType');
        select.disabled = true;
        select.innerHTML = '<option value="">Loading case types from the court…</option>';
        setFieldError('case_type', '');
        try {
            const result = await api('/api/case-types');
            select.innerHTML = '<option value="">Select a case type</option>';
            result.data.forEach((caseType) => {
                const option = document.createElement('option');
                option.value = caseType.value;
                option.textContent = caseType.label;
                select.appendChild(option);
            });
            select.disabled = false;
        } catch (err) {
            select.innerHTML = '<option value="">Case types unavailable</option>';
            const errorEl = $('#caseTypeError');
            errorEl.innerHTML = `${escapeHtml(err.message)} <button class="link-btn" type="button" data-retry-types>Retry</button>`;
            $('#caseType').closest('.field').classList.add('is-invalid');
        }
    }

    function animateNumber(el, target, suffix = '') {
        const start = parseFloat(el.dataset.value || '0') || 0;
        el.dataset.value = String(target);
        if (prefersReducedMotion() || start === target) {
            el.textContent = Math.round(target) + suffix;
            return;
        }
        const duration = 700;
        const t0 = performance.now();
        const step = (now) => {
            const p = Math.min((now - t0) / duration, 1);
            const eased = 1 - Math.pow(1 - p, 3);
            el.textContent = Math.round(start + (target - start) * eased) + suffix;
            if (p < 1) requestAnimationFrame(step);
        };
        requestAnimationFrame(step);
    }

    function renderSparkline(activity) {
        const spark = $('#sparkline');
        const counts = new Map((activity || []).map((d) => [d.date, d.count]));
        const days = [];
        for (let i = 6; i >= 0; i--) {
            const d = new Date();
            d.setUTCDate(d.getUTCDate() - i);
            const key = d.toISOString().slice(0, 10);
            days.push({ key, count: counts.get(key) || 0 });
        }
        const max = Math.max(1, ...days.map((d) => d.count));
        spark.replaceChildren(...days.map((d, i) => {
            const bar = document.createElement('span');
            bar.className = 'spark__bar' + (i === 6 ? ' is-today' : '');
            bar.style.height = `${Math.max(10, (d.count / max) * 100)}%`; // CSSOM is CSP-safe
            bar.style.animationDelay = `${i * 40}ms`;
            bar.title = `${d.key}: ${d.count} ${d.count === 1 ? 'query' : 'queries'}`;
            return bar;
        }));
    }

    async function loadStats() {
        const container = $('#stats');
        try {
            const s = (await api('/api/stats')).data;
            $$('[data-stat]', container).forEach((el) => {
                animateNumber(el, Number(s[el.dataset.stat]) || 0, el.dataset.suffix || '');
            });
            renderSparkline(s.recent_activity);
            $('#successBar').style.width = `${Math.min(100, s.success_rate || 0)}%`;
            $('#successCaption').textContent = s.total_queries
                ? `${s.successful_queries} found · ${s.failed_queries} not found or failed`
                : 'No searches yet';
            $('#savedCaption').textContent = `${s.saved_cases} saved ${s.saved_cases === 1 ? 'result' : 'results'}`;
        } catch (_) {
            $$('[data-stat]', container).forEach((el) => { el.textContent = '—'; });
            $('#successCaption').textContent = 'Stats unavailable';
        } finally {
            container.setAttribute('aria-busy', 'false');
        }
    }

    function historySkeleton(rows = 4) {
        return Array.from({ length: rows }, () => `
            <div class="history__skeleton" aria-hidden="true">
                <span class="skeleton skeleton--dot"></span>
                <span class="stack"><span class="skeleton skeleton--line w-40"></span><span class="skeleton skeleton--line w-30"></span></span>
                <span class="skeleton skeleton--line"></span>
            </div>`).join('');
    }

    let historyItems = new Map();

    function historyRow(item) {
        const label = `${item.case_type} ${item.case_number}/${item.filing_year}`;
        const badge = item.saved
            ? `<span class="badge badge--accent">${icon('file-text')} Saved</span>`
            : item.success
                ? '<span class="badge badge--success">Found</span>'
                : '<span class="badge badge--danger">Failed</span>';
        const action = item.saved ? 'Open saved result for' : 'Search again for';
        return `
            <li class="history__item">
                <button class="history__btn" type="button" data-history-id="${item.id}"
                        aria-label="${escapeHtml(action)} ${escapeHtml(label)}">
                    <span class="history__dot ${item.success ? 'is-ok' : 'is-fail'}">${icon(item.success ? 'check-circle' : 'x-circle')}</span>
                    <span class="history__label">
                        <span class="history__case">${escapeHtml(label)}</span>
                        <span class="history__time" title="${escapeHtml(new Date(item.timestamp).toLocaleString())}">${escapeHtml(relativeTime(item.timestamp))}</span>
                        ${!item.success && item.error ? `<span class="history__error">${escapeHtml(item.error)}</span>` : ''}
                    </span>
                    ${badge}
                    ${icon('chevron-right', 'history__chev')}
                </button>
                <button class="icon-btn history__delete" type="button" data-delete-history="${item.id}"
                        aria-label="Delete ${escapeHtml(label)} from history" title="Delete from history">${icon('trash')}</button>
            </li>`;
    }

    async function loadQueryHistory({ showSkeleton = false } = {}) {
        const container = $('#queryHistory');
        if (showSkeleton) container.innerHTML = historySkeleton();
        container.setAttribute('aria-busy', 'true');
        try {
            const result = await api('/api/query-history?page=1&per_page=10');
            historyItems = new Map(result.data.map((item) => [String(item.id), item]));
            $('#clearHistory').disabled = result.data.length === 0;
            if (!result.data.length) {
                container.innerHTML = stateBlock({
                    iconName: 'clock',
                    title: 'No searches yet',
                    text: 'Your searches will appear here. Successful results are saved so you can reopen them without another CAPTCHA.',
                });
                return;
            }
            container.innerHTML = `<ul class="history__list">${result.data.map(historyRow).join('')}</ul>`;
        } catch (err) {
            container.innerHTML = stateBlock({
                iconName: 'alert',
                tone: 'error',
                title: 'Couldn’t load history',
                text: err.message,
                action: `<button class="btn btn--secondary btn--sm" type="button" data-retry-history>${icon('refresh')} Try again</button>`,
            });
        } finally {
            container.setAttribute('aria-busy', 'false');
        }
    }

    async function deleteHistoryItem(id) {
        try {
            await api(`/api/query-history/${encodeURIComponent(id)}`, { method: 'DELETE' });
            toast('Removed from history', '', 'success', 2500);
        } catch (err) {
            toast('Couldn’t delete', err.message, 'error');
        }
        await Promise.all([loadQueryHistory(), loadStats()]);
    }

    async function clearHistory() {
        const ok = await confirmDialog({
            title: 'Clear all history?',
            text: 'This permanently deletes every logged search. Saved case results are kept and can still be reopened by searching.',
            confirmLabel: 'Clear history',
        });
        if (!ok) return;
        try {
            const result = await api('/api/query-history', { method: 'DELETE' });
            toast('History cleared', `${result.deleted} ${result.deleted === 1 ? 'entry' : 'entries'} deleted.`, 'success');
        } catch (err) {
            toast('Couldn’t clear history', err.message, 'error');
        }
        await Promise.all([loadQueryHistory({ showSkeleton: true }), loadStats()]);
        if ($('#clearHistory').disabled) $('#refreshHistory').focus();
    }

    // ------------------------------------------------------------------ CAPTCHA

    const captcha = { sessionId: null, expiresAt: 0, timer: null, loading: null };

    function setCaptchaTimer() {
        clearInterval(captcha.timer);
        const label = $('#captchaTimer');
        const tick = () => {
            const left = Math.max(0, Math.round((captcha.expiresAt - Date.now()) / 1000));
            if (!captcha.sessionId) {
                label.textContent = '';
                return;
            }
            if (left <= 0) {
                clearInterval(captcha.timer);
                label.textContent = 'Expired — loading a new code…';
                loadCaptcha();
                return;
            }
            label.textContent = left <= 60 ? `Expires in ${left}s` : '';
        };
        tick();
        captcha.timer = setInterval(tick, 1000);
    }

    function loadCaptcha({ keepError = false } = {}) {
        if (captcha.loading) return captcha.loading;
        const display = $('#captchaDisplay');
        const wrap = display.closest('.captcha');
        const refresh = $('#captchaRefresh');
        captcha.sessionId = null;
        refresh.disabled = true;
        wrap.classList.remove('is-stale');
        display.innerHTML = '<span class="skeleton captcha__skeleton"></span><span class="sr-only">Loading CAPTCHA from the court…</span>';
        $('#captchaInput').value = '';

        captcha.loading = (async () => {
            try {
                const result = await api('/api/search-session', { method: 'POST' });
                captcha.sessionId = result.session_id;
                captcha.expiresAt = Date.now() + (result.expires_in - 5) * 1000;
                const c = result.captcha || {};
                if (c.kind === 'image' && String(c.value).startsWith('data:image/')) {
                    display.innerHTML = '';
                    const img = document.createElement('img');
                    img.className = 'captcha__img';
                    img.alt = 'CAPTCHA image from the court website';
                    img.src = c.value;
                    display.appendChild(img);
                } else {
                    const code = String(c.value || '');
                    display.innerHTML = `<span class="captcha__code" aria-label="CAPTCHA code: ${escapeHtml(code.split('').join(' '))}">${escapeHtml(code)}</span>`;
                }
                setCaptchaTimer();
                if (!keepError) setFieldError('captcha', '');
            } catch (err) {
                display.innerHTML = `<span class="captcha__error">${icon('alert')} Couldn’t load CAPTCHA</span>`;
                setFieldError('captcha', err.message);
            } finally {
                refresh.disabled = false;
                captcha.loading = null;
            }
        })();
        return captcha.loading;
    }

    // ---------------------------------------------------------------- search flow

    const FIELDS = {
        case_type: { input: '#caseType', error: '#caseTypeError', match: /case type/i },
        case_number: { input: '#caseNumber', error: '#caseNumberError', match: /case number/i },
        filing_year: { input: '#filingYear', error: '#filingYearError', match: /year/i },
        captcha: { input: '#captchaInput', error: '#captchaError', match: /captcha/i },
    };

    function setFieldError(name, message) {
        const cfg = FIELDS[name];
        const input = $(cfg.input);
        input.closest('.field').classList.toggle('is-invalid', Boolean(message));
        input.setAttribute('aria-invalid', message ? 'true' : 'false');
        $(cfg.error).textContent = message || '';
    }

    function clearErrors() {
        Object.keys(FIELDS).forEach((name) => setFieldError(name, ''));
    }

    function validate(data) {
        const errors = {};
        if (!data.case_type) errors.case_type = 'Choose a case type.';
        if (!data.case_number) errors.case_number = 'Enter a case number.';
        else if (!/^\d{1,10}$/.test(data.case_number)) errors.case_number = 'Use up to 10 digits only.';
        else if (Number(data.case_number) === 0) errors.case_number = 'Must be greater than zero.';
        const year = Number(data.filing_year);
        if (!data.filing_year) errors.filing_year = 'Enter a filing year.';
        else if (!Number.isInteger(year) || year < MIN_YEAR || year > CURRENT_YEAR) {
            errors.filing_year = `Between ${MIN_YEAR} and ${CURRENT_YEAR}.`;
        }
        if (!data.captcha) errors.captcha = 'Type the code shown above.';
        else if (!/^[A-Za-z0-9]{1,12}$/.test(data.captcha)) errors.captcha = 'Letters and numbers only.';
        return errors;
    }

    function applyServerErrors(details) {
        let mapped = false;
        (details || []).forEach((msg) => {
            for (const [name, cfg] of Object.entries(FIELDS)) {
                if (cfg.match.test(msg)) {
                    setFieldError(name, msg);
                    mapped = true;
                    break;
                }
            }
        });
        return mapped;
    }

    function setLoading(loading, message = 'Searching the Delhi High Court website…') {
        const btn = $('#searchBtn');
        btn.disabled = loading;
        btn.classList.toggle('is-loading', loading);
        btn.setAttribute('aria-busy', String(loading));
        $('.btn__label', btn).textContent = loading ? 'Searching…' : 'Search case';
        const panel = $('#resultsPanel');
        panel.setAttribute('aria-busy', String(loading));
        if (loading) {
            panel.innerHTML = `
                <div class="results-skeleton" aria-hidden="true">
                    <span class="skeleton skeleton--line w-80"></span>
                    <span class="skeleton skeleton--line w-30"></span>
                    <span class="skeleton skeleton--title"></span>
                    <div class="info-grid">
                        <span class="skeleton skeleton--block"></span>
                        <span class="skeleton skeleton--block"></span>
                        <span class="skeleton skeleton--block"></span>
                    </div>
                    <span class="skeleton skeleton--line w-60"></span>
                </div>
                <span class="sr-only">${escapeHtml(message)}</span>`;
        }
    }

    function renderInfoBox(iconName, title, rows) {
        return `
            <section class="info">
                <h4 class="info__head">${icon(iconName)} ${escapeHtml(title)}</h4>
                <dl>${rows.map(([k, v]) => `<div><dt>${escapeHtml(k)}</dt><dd>${escapeHtml(v || 'Not listed')}</dd></div>`).join('')}</dl>
            </section>`;
    }

    function statusBadge(status) {
        if (!status) return `<span class="badge badge--neutral">${icon('gavel')} Status not listed</span>`;
        const tone = /dispos|dismiss|withdrawn|closed/i.test(status) ? 'neutral'
            : /pend/i.test(status) ? 'warning' : 'accent';
        return `<span class="badge badge--${tone}">${icon('gavel')} ${escapeHtml(status)}</span>`;
    }

    function renderMatch(match, query) {
        const links = Array.isArray(match.links) ? match.links : [];
        const details = Array.isArray(match.details) ? match.details : [];
        const title = match.case_number || `${query.case_type} ${query.case_number}/${query.filing_year}`;
        return `
            <article class="match">
                <header class="case-head">
                    <div>
                        <div class="case-head__kicker">${escapeHtml(query.case_type)}</div>
                        <h3 class="case-head__title">
                            <span>${escapeHtml(title)}</span>
                            <button class="icon-btn copy-btn" type="button" data-copy="${escapeHtml(title)}" aria-label="Copy case number" title="Copy case number">${icon('copy')}</button>
                        </h3>
                        <div class="case-head__badges">${statusBadge(match.status)}</div>
                    </div>
                </header>

                <div class="info-grid">
                    ${renderInfoBox('users', 'Parties', [['Petitioner', match.petitioner], ['Respondent', match.respondent]])}
                    ${renderInfoBox('calendar', 'Hearings', [['Next date', match.next_date], ['Last date', match.last_date]])}
                    ${renderInfoBox('map-pin', 'Court', [['Court number', match.court_number]])}
                </div>

                <div>
                    <div class="section-label">Orders &amp; documents</div>
                    ${links.length ? `<div class="links">${links.map((l) => `
                        <a class="btn btn--secondary btn--sm" href="${escapeHtml(safeUrl(l.url))}" target="_blank" rel="noopener noreferrer">
                            ${icon('external')} ${escapeHtml(l.label)}
                            <span class="sr-only">(opens the court website in a new tab)</span>
                        </a>`).join('')}</div>`
                        : '<p class="muted">The court listed no document links for this case.</p>'}
                    ${details.length ? `<ul class="details">${details.map((d) => `<li>${escapeHtml(d)}</li>`).join('')}</ul>` : ''}
                </div>
            </article>`;
    }

    let lastQuery = null;

    function displayResults(body, query) {
        const matches = (body.data && Array.isArray(body.data.matches)) ? body.data.matches : [];
        const when = body.fetched_at ? new Date(body.fetched_at) : null;
        const whenText = when ? `${relativeTime(body.fetched_at)} (${when.toLocaleString()})` : '';
        const host = hostOf(body.source_url);
        const meta = body.saved
            ? `<div class="result-meta result-meta--saved">
                   <span class="result-meta__text">${icon('file-text')} Saved result from ${escapeHtml(host)}, fetched ${escapeHtml(whenText)}</span>
                   <button class="btn btn--secondary btn--sm" type="button" data-refresh-case>${icon('refresh')} Fetch latest</button>
               </div>`
            : `<div class="result-meta">
                   <span class="result-meta__text">${icon('check-circle')} Live from ${escapeHtml(host)} · ${escapeHtml(whenText)}</span>
                   ${matches.length > 1 ? `<span class="badge badge--neutral">${matches.length} matches</span>` : ''}
               </div>`;

        $('#resultsPanel').innerHTML = `
            <div class="enter">
                ${meta}
                <div class="matches">${matches.map((m) => renderMatch(m, query)).join('')}</div>
            </div>`;
    }

    function displayError(err) {
        const panel = $('#resultsPanel');
        if (err.code === 'not_found') {
            panel.innerHTML = stateBlock({
                iconName: 'search',
                title: 'No matching case',
                text: 'The Delhi High Court website returned no case for these details. Check the case type, number and year, then try again.',
            });
            return;
        }
        const unavailable = err.code === 'portal_unavailable' || err.code === 'network';
        panel.innerHTML = stateBlock({
            iconName: 'alert',
            tone: 'error',
            title: unavailable ? 'The court website isn’t responding' : 'We couldn’t fetch that case',
            text: err.message,
            action: `<button class="btn btn--secondary btn--sm" type="button" data-focus-captcha>${icon('refresh')} Try again</button>`,
        });
    }

    function revealResults() {
        const panel = $('#resultsPanel');
        const rect = panel.getBoundingClientRect();
        if (rect.top > window.innerHeight * 0.6 || rect.top < 0) {
            panel.scrollIntoView({ behavior: prefersReducedMotion() ? 'auto' : 'smooth', block: 'start' });
        }
        panel.focus({ preventScroll: true });
    }

    function focusCaptcha() {
        $('#search').scrollIntoView({ behavior: prefersReducedMotion() ? 'auto' : 'smooth' });
        setTimeout(() => $('#captchaInput').focus({ preventScroll: true }), prefersReducedMotion() ? 0 : 300);
    }

    function fillForm(query) {
        const select = $('#caseType');
        if (![...select.options].some((o) => o.value === query.case_type)) {
            const option = document.createElement('option');
            option.value = query.case_type;
            option.textContent = query.case_type;
            select.appendChild(option);
        }
        select.value = query.case_type;
        $('#caseNumber').value = query.case_number;
        $('#filingYear').value = query.filing_year;
        clearErrors();
    }

    let inFlight = false;

    async function submitSearch() {
        if (inFlight) return;
        const form = $('#caseForm');
        const data = Object.fromEntries(new FormData(form).entries());
        data.case_type = $('#caseType').value;
        data.case_number = (data.case_number || '').trim();
        data.filing_year = (data.filing_year || '').trim();
        data.captcha = (data.captcha || '').trim();

        clearErrors();
        const errors = validate(data);
        if (Object.keys(errors).length) {
            Object.entries(errors).forEach(([name, msg]) => setFieldError(name, msg));
            $(FIELDS[Object.keys(errors)[0]].input).focus();
            return;
        }
        if (!captcha.sessionId) {
            setFieldError('captcha', 'The CAPTCHA is still loading or expired. Type the new code.');
            await loadCaptcha();
            $('#captchaInput').focus();
            return;
        }

        const query = { case_type: data.case_type, case_number: data.case_number, filing_year: data.filing_year };
        const sessionId = captcha.sessionId;
        captcha.sessionId = null; // single use on the server
        $('#captchaDisplay').closest('.captcha').classList.add('is-stale');
        inFlight = true;
        setLoading(true);
        revealResults();
        try {
            const body = await api('/api/fetch-case', {
                method: 'POST',
                body: JSON.stringify({ ...query, session_id: sessionId, captcha: data.captcha }),
            });
            lastQuery = query;
            displayResults(body, query);
            const n = body.data.matches.length;
            toast('Case found', `${n} ${n === 1 ? 'match' : 'matches'} from the Delhi High Court.`, 'success', 3000);
        } catch (err) {
            if (err.code === 'captcha_invalid' || err.code === 'captcha_expired') {
                setFieldError('captcha', err.message);
                $('#resultsPanel').innerHTML = stateBlock({
                    iconName: 'shield',
                    title: 'CAPTCHA not accepted',
                    text: 'The court rejected the code. A new one has been loaded. Type it and search again.',
                });
                focusCaptcha();
            } else if (err.code === 'invalid_input') {
                applyServerErrors(err.details);
                displayError(err);
            } else {
                displayError(err);
                if (err.code !== 'not_found') toast('Search failed', err.message, 'error');
            }
        } finally {
            inFlight = false;
            setLoading(false);
            loadCaptcha({ keepError: true }); // the code is single-use: always get a fresh one
            loadQueryHistory();
            loadStats();
        }
    }

    async function openSavedOrPrefill(item) {
        const query = { case_type: item.case_type, case_number: item.case_number, filing_year: item.filing_year };
        fillForm(query);
        if (!item.saved) {
            $('#resultsPanel').innerHTML = stateBlock({
                iconName: 'search',
                title: 'Ready to search again',
                text: 'The form is filled in. Type the CAPTCHA and press Search to fetch this case from the court.',
            });
            focusCaptcha();
            return;
        }
        setLoading(true, 'Loading saved result…');
        revealResults();
        try {
            const params = new URLSearchParams(query);
            const body = await api(`/api/cases?${params}`);
            lastQuery = query;
            displayResults(body, query);
        } catch (err) {
            displayError(err);
            toast('Couldn’t open saved result', err.message, 'error');
        } finally {
            setLoading(false);
        }
    }

    function initForm() {
        const form = $('#caseForm');
        const year = $('#filingYear');
        year.max = String(CURRENT_YEAR);
        year.min = String(MIN_YEAR);
        year.value = String(CURRENT_YEAR);

        form.addEventListener('submit', (e) => {
            e.preventDefault();
            submitSearch();
        });

        $('#caseNumber').addEventListener('input', (e) => {
            const digits = e.target.value.replace(/\D+/g, '').slice(0, 10);
            if (digits !== e.target.value) e.target.value = digits;
        });
        $('#captchaInput').addEventListener('input', (e) => {
            const clean = e.target.value.replace(/[^A-Za-z0-9]+/g, '').slice(0, 12);
            if (clean !== e.target.value) e.target.value = clean;
        });
        Object.entries(FIELDS).forEach(([name, cfg]) => {
            $(cfg.input).addEventListener('input', () => setFieldError(name, ''));
            $(cfg.input).addEventListener('change', () => setFieldError(name, ''));
        });
        $('#captchaRefresh').addEventListener('click', () => {
            loadCaptcha().then(() => $('#captchaInput').focus());
        });

        document.addEventListener('click', (e) => {
            if (e.target.closest('[data-retry-types]')) loadCaseTypes();
            if (e.target.closest('[data-retry-history]')) loadQueryHistory({ showSkeleton: true });
            if (e.target.closest('[data-focus-captcha]')) focusCaptcha();

            if (e.target.closest('[data-refresh-case]') && lastQuery) {
                fillForm(lastQuery);
                focusCaptcha();
                toast('Type the CAPTCHA', 'Then press Search to fetch the latest data from the court.', 'info', 4000);
            }

            const copy = e.target.closest('[data-copy]');
            if (copy) {
                navigator.clipboard.writeText(copy.dataset.copy).then(
                    () => toast('Copied', copy.dataset.copy, 'success', 2500),
                    () => toast('Copy failed', 'Your browser blocked clipboard access.', 'error'),
                );
            }

            const del = e.target.closest('[data-delete-history]');
            if (del) {
                deleteHistoryItem(del.dataset.deleteHistory);
                return;
            }
            const open = e.target.closest('[data-history-id]');
            if (open) {
                const item = historyItems.get(open.dataset.historyId);
                if (item) openSavedOrPrefill(item);
            }
        });

        $('#refreshHistory').addEventListener('click', async (e) => {
            const btn = e.currentTarget;
            btn.disabled = true;
            await Promise.all([loadQueryHistory({ showSkeleton: true }), loadStats()]);
            btn.disabled = false;
        });
        $('#clearHistory').addEventListener('click', clearHistory);
    }

    // ---------------------------------------------------------------------- boot

    document.addEventListener('DOMContentLoaded', () => {
        initTheme();
        initNavbar();
        initDrawer();
        initModal();
        closeOnBackdrop($('#confirmModal'));
        initSearchShortcuts();
        initForm();

        loadSource();
        loadCaseTypes();
        loadCaptcha();
        loadStats();
        loadQueryHistory({ showSkeleton: true });
    });
})();

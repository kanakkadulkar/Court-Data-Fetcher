'use strict';

/*
 * Court Data Fetcher - frontend
 * Sections: utilities · UI primitives (icons, toasts, theme, drawer, modal, tabs)
 *           · data (case types, stats, history, mode) · search flow · boot
 * All server-provided values are escaped before they reach innerHTML (strict CSP, no inline JS).
 */
(function () {
    const $ = (sel, root = document) => root.querySelector(sel);
    const $$ = (sel, root = document) => Array.from(root.querySelectorAll(sel));
    const prefersReducedMotion = () =>
        window.matchMedia && window.matchMedia('(prefers-reduced-motion: reduce)').matches;

    const MIN_YEAR = 2000;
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

    // Only same-origin relative paths or http(s) URLs may be used as hrefs.
    function safeUrl(value) {
        const url = String(value ?? '');
        if (url.startsWith('/') && !url.startsWith('//')) return url;
        try {
            const parsed = new URL(url);
            if (parsed.protocol === 'http:' || parsed.protocol === 'https:') return parsed.href;
        } catch (_) { /* not a URL */ }
        return '#';
    }

    async function getJson(url, options) {
        const response = await fetch(url, options);
        let body;
        try {
            body = await response.json();
        } catch (_) {
            body = { success: false, error: `Unexpected response (HTTP ${response.status})` };
        }
        return body;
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

    // Modal ------------------------------------------------------------------------
    function initModal() {
        const modal = $('#aboutModal');
        let opener = null;
        document.addEventListener('click', (e) => {
            const open = e.target.closest('[data-open-about]');
            if (open) {
                opener = open;
                if (typeof modal.showModal === 'function') modal.showModal();
                else modal.setAttribute('open', '');
                return;
            }
            if (e.target.closest('[data-close-modal]')) modal.close();
        });
        // Click on the backdrop (outside the dialog box) closes it.
        modal.addEventListener('click', (e) => {
            const r = modal.getBoundingClientRect();
            const inside = e.clientX >= r.left && e.clientX <= r.right && e.clientY >= r.top && e.clientY <= r.bottom;
            if (!inside) modal.close();
        });
        modal.addEventListener('close', () => {
            if (opener && document.contains(opener) && opener.offsetParent !== null) opener.focus();
        });
    }

    // Accessible tabs (arrow keys, Home/End) --------------------------------------
    function initTabs(root) {
        const tabs = $$('[role="tab"]', root);
        const select = (tab, focus = false) => {
            tabs.forEach((t) => {
                const selected = t === tab;
                t.setAttribute('aria-selected', String(selected));
                t.tabIndex = selected ? 0 : -1;
                document.getElementById(t.getAttribute('aria-controls')).hidden = !selected;
            });
            if (focus) tab.focus();
        };
        tabs.forEach((tab, i) => {
            tab.addEventListener('click', () => select(tab));
            tab.addEventListener('keydown', (e) => {
                let next = null;
                if (e.key === 'ArrowRight') next = tabs[(i + 1) % tabs.length];
                if (e.key === 'ArrowLeft') next = tabs[(i - 1 + tabs.length) % tabs.length];
                if (e.key === 'Home') next = tabs[0];
                if (e.key === 'End') next = tabs[tabs.length - 1];
                if (next) {
                    e.preventDefault();
                    select(next, true);
                }
            });
        });
    }

    // "Search" CTAs scroll to the form and focus the first field.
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

    async function loadMode() {
        try {
            const health = await getJson('/health');
            const demo = health.source === 'mock_data';
            const badge = $('#modeBadgeNav');
            badge.innerHTML = demo ? `${icon('info')} Demo data` : `${icon('activity')} Live`;
            badge.className = `badge ${demo ? 'badge--demo' : 'badge--success'}`;
            $('#modeNotice').classList.toggle('hidden', !demo);
        } catch (_) { /* non-essential */ }
    }

    async function loadCaseTypes() {
        const select = $('#caseType');
        try {
            const result = await getJson('/api/case-types');
            if (!result.success) throw new Error(result.error);
            select.innerHTML = '<option value="">Select a case type</option>';
            result.data.forEach((caseType) => {
                const option = document.createElement('option');
                option.value = caseType.value;
                option.textContent = caseType.label;
                select.appendChild(option);
            });
        } catch (_) {
            select.innerHTML = '<option value="">Couldn’t load case types</option>';
            toast('Case types unavailable', 'Check your connection and refresh the page.', 'error');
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
            const result = await getJson('/api/stats');
            if (!result.success) throw new Error(result.error);
            const s = result.data;
            $$('[data-stat]', container).forEach((el) => {
                animateNumber(el, Number(s[el.dataset.stat]) || 0, el.dataset.suffix || '');
            });
            renderSparkline(s.recent_activity);
            $('#successBar').style.width = `${Math.min(100, s.success_rate || 0)}%`;
            $('#successCaption').textContent = s.total_queries
                ? `${s.successful_queries} succeeded · ${s.failed_queries} failed`
                : 'No queries yet';
        } catch (_) {
            $$('[data-stat]', container).forEach((el) => { el.textContent = '—'; });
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

    async function loadQueryHistory({ showSkeleton = false } = {}) {
        const container = $('#queryHistory');
        if (showSkeleton) container.innerHTML = historySkeleton();
        container.setAttribute('aria-busy', 'true');
        try {
            const result = await getJson('/api/query-history?page=1&per_page=8');
            if (!result.success) throw new Error(result.error);
            if (!result.data.length) {
                container.innerHTML = stateBlock({
                    iconName: 'clock',
                    title: 'No queries yet',
                    text: 'Your searches will appear here so you can run them again with one click.',
                });
                return;
            }
            container.innerHTML = `<ul class="history__list">${result.data.map((item) => `
                <li class="history__item">
                    <button class="history__btn" type="button"
                            data-case-type="${escapeHtml(item.case_type)}"
                            data-case-number="${escapeHtml(item.case_number)}"
                            data-filing-year="${escapeHtml(item.filing_year)}"
                            aria-label="Search again for ${escapeHtml(item.case_type)} ${escapeHtml(item.case_number)} of ${escapeHtml(item.filing_year)}">
                        <span class="history__dot ${item.success ? 'is-ok' : 'is-fail'}">${icon(item.success ? 'check-circle' : 'x-circle')}</span>
                        <span class="history__label">
                            <span class="history__case">${escapeHtml(item.case_type)} ${escapeHtml(item.case_number)}/${escapeHtml(item.filing_year)}</span>
                            <span class="history__time" title="${escapeHtml(new Date(item.timestamp).toLocaleString())}">${escapeHtml(relativeTime(item.timestamp))}</span>
                        </span>
                        <span class="badge ${item.success ? 'badge--success' : 'badge--danger'}">${item.success ? 'Success' : 'Failed'}</span>
                        ${icon('chevron-right', 'history__chev')}
                    </button>
                </li>`).join('')}</ul>`;
        } catch (_) {
            container.innerHTML = stateBlock({
                iconName: 'alert',
                tone: 'error',
                title: 'Couldn’t load history',
                text: 'Something went wrong while loading recent queries.',
                action: `<button class="btn btn--secondary btn--sm" type="button" data-retry-history>${icon('refresh')} Try again</button>`,
            });
        } finally {
            container.setAttribute('aria-busy', 'false');
        }
    }

    // ---------------------------------------------------------------- search flow

    const FIELDS = {
        case_type: { input: '#caseType', error: '#caseTypeError', match: /case type/i },
        case_number: { input: '#caseNumber', error: '#caseNumberError', match: /case number/i },
        filing_year: { input: '#filingYear', error: '#filingYearError', match: /year/i },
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

    function setLoading(loading) {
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
                    <span class="skeleton skeleton--line w-30"></span>
                    <span class="skeleton skeleton--title"></span>
                    <div class="info-grid">
                        <span class="skeleton skeleton--block"></span>
                        <span class="skeleton skeleton--block"></span>
                        <span class="skeleton skeleton--block"></span>
                    </div>
                    <span class="skeleton skeleton--line w-80"></span>
                    <span class="skeleton skeleton--line w-60"></span>
                    <span class="skeleton skeleton--line w-40"></span>
                </div>
                <span class="sr-only">Loading case details…</span>`;
        }
    }

    function renderInfoBox(iconName, title, rows) {
        return `
            <section class="info">
                <h4 class="info__head">${icon(iconName)} ${escapeHtml(title)}</h4>
                <dl>${rows.map(([k, v]) => `<div><dt>${escapeHtml(k)}</dt><dd>${escapeHtml(v || 'N/A')}</dd></div>`).join('')}</dl>
            </section>`;
    }

    function renderOrders(orders) {
        if (!orders.length) {
            return stateBlock({ iconName: 'file-text', title: 'No orders yet', text: 'No orders or judgments have been published for this case.' });
        }
        return `<div class="orders">${orders.map((order) => `
            <article class="order">
                <span class="order__icon" aria-hidden="true">${icon('file-text')}</span>
                <div class="order__body">
                    <div class="order__meta">
                        <span class="badge badge--accent">${escapeHtml(order.type || 'Order')}</span>
                        <span class="order__date">${escapeHtml([order.date, order.pages ? `${order.pages} pages` : ''].filter(Boolean).join(' · '))}</span>
                    </div>
                    <div class="order__desc">${escapeHtml(order.description)}</div>
                </div>
                <a class="btn btn--secondary btn--sm" href="${escapeHtml(safeUrl(order.pdf_link))}"
                   target="_blank" rel="noopener noreferrer">
                    ${icon('download')} Download
                    <span class="sr-only">${escapeHtml(order.type || 'order')} dated ${escapeHtml(order.date)}</span>
                </a>
            </article>`).join('')}</div>`;
    }

    function renderTimeline(history) {
        if (!history.length) {
            return stateBlock({ iconName: 'clock', title: 'No history', text: 'No events have been recorded for this case.' });
        }
        return `<ol class="timeline">${history.map((e) => `
            <li class="timeline__item">
                <div class="timeline__date">${escapeHtml(e.date)}</div>
                <div class="timeline__event">${escapeHtml(e.event)}</div>
            </li>`).join('')}</ol>`;
    }

    function urgencyBadge(urgency) {
        if (!urgency) return '';
        const tone = /very/i.test(urgency) ? 'danger' : /urgent/i.test(urgency) ? 'warning' : 'neutral';
        return `<span class="badge badge--${tone}">${icon('alert')} ${escapeHtml(urgency)}</span>`;
    }

    function displayResults(data, source) {
        const parties = data.parties || {};
        const orders = Array.isArray(data.orders) ? data.orders : [];
        const history = Array.isArray(data.case_history) ? data.case_history : [];
        const panel = $('#resultsPanel');

        panel.innerHTML = `
            <div class="enter">
                <header class="case-head">
                    <div>
                        <div class="case-head__kicker">${escapeHtml(data.case_type_full || 'Case')}</div>
                        <h3 class="case-head__title">
                            <span id="caseNumberText">${escapeHtml(data.case_number)}</span>
                            <button class="icon-btn copy-btn" type="button" id="copyCase" aria-label="Copy case number" title="Copy case number">${icon('copy')}</button>
                        </h3>
                        <div class="case-head__badges">
                            <span class="badge badge--accent">${icon('gavel')} ${escapeHtml(data.status || 'Unknown status')}</span>
                            ${urgencyBadge(data.urgency)}
                            ${source === 'mock_data' ? `<span class="badge badge--demo">${icon('info')} Demo data</span>` : ''}
                        </div>
                    </div>
                </header>

                <div class="info-grid">
                    ${renderInfoBox('users', 'Parties', [['Petitioner', parties.petitioner], ['Respondent', parties.respondent]])}
                    ${renderInfoBox('calendar', 'Key dates', [['Filed', data.filing_date], ['Next hearing', data.next_hearing]])}
                    ${renderInfoBox('map-pin', 'Court', [['Bench', data.judge], ['Courtroom', data.court_number]])}
                </div>

                <div class="tabs">
                    <div class="tabs__list" role="tablist" aria-label="Case details">
                        <button class="tabs__tab" type="button" role="tab" id="tab-orders" aria-controls="panel-orders" aria-selected="true">
                            ${icon('file-text')} Orders <span class="tabs__count">${orders.length}</span>
                        </button>
                        <button class="tabs__tab" type="button" role="tab" id="tab-timeline" aria-controls="panel-timeline" aria-selected="false" tabindex="-1">
                            ${icon('clock')} Timeline <span class="tabs__count">${history.length}</span>
                        </button>
                    </div>
                    <div class="tabs__panel" role="tabpanel" id="panel-orders" aria-labelledby="tab-orders" tabindex="0">${renderOrders(orders)}</div>
                    <div class="tabs__panel" role="tabpanel" id="panel-timeline" aria-labelledby="tab-timeline" tabindex="0" hidden>${renderTimeline(history)}</div>
                </div>
            </div>`;

        initTabs(panel);
        $('#copyCase').addEventListener('click', async () => {
            try {
                await navigator.clipboard.writeText(data.case_number);
                toast('Copied', `${data.case_number} copied to clipboard.`, 'success', 2500);
            } catch (_) {
                toast('Copy failed', 'Your browser blocked clipboard access.', 'error');
            }
        });
    }

    function displayError(message) {
        $('#resultsPanel').innerHTML = stateBlock({
            iconName: 'alert',
            tone: 'error',
            title: 'We couldn’t fetch that case',
            text: message,
            action: `<button class="btn btn--secondary btn--sm" type="button" data-retry-search>${icon('refresh')} Try again</button>`,
        });
    }

    function revealResults() {
        const panel = $('#resultsPanel');
        const rect = panel.getBoundingClientRect();
        // On single-column layouts the results sit below the form; bring them into view.
        if (rect.top > window.innerHeight * 0.6 || rect.top < 0) {
            panel.scrollIntoView({ behavior: prefersReducedMotion() ? 'auto' : 'smooth', block: 'start' });
        }
        panel.focus({ preventScroll: true });
    }

    let inFlight = false;

    async function submitSearch() {
        if (inFlight) return;
        const form = $('#caseForm');
        const data = Object.fromEntries(new FormData(form).entries());
        data.case_number = (data.case_number || '').trim();
        data.filing_year = (data.filing_year || '').trim();

        clearErrors();
        const errors = validate(data);
        if (Object.keys(errors).length) {
            Object.entries(errors).forEach(([name, msg]) => setFieldError(name, msg));
            $(FIELDS[Object.keys(errors)[0]].input).focus();
            return;
        }

        inFlight = true;
        setLoading(true);
        revealResults();
        try {
            const result = await getJson('/api/fetch-case', {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify(data),
            });

            if (result.success) {
                displayResults(result.data, result.source);
                toast('Case loaded', result.data.case_number, 'success', 3000);
            } else {
                const message = result.error || 'Unknown error';
                if (applyServerErrors(result.details)) {
                    displayError('Please fix the highlighted fields and try again.');
                } else {
                    displayError(message);
                }
                toast('Search failed', message, 'error');
            }
            loadQueryHistory();
            loadStats();
        } catch (_) {
            const msg = 'Network error. Check your connection and try again.';
            displayError(msg);
            toast('Connection problem', msg, 'error');
        } finally {
            inFlight = false;
            setLoading(false);
        }
    }

    function initForm() {
        const form = $('#caseForm');
        const year = $('#filingYear');
        year.max = String(CURRENT_YEAR);
        year.value = String(CURRENT_YEAR);

        form.addEventListener('submit', (e) => {
            e.preventDefault();
            submitSearch();
        });

        // Keep case number numeric and clear a field's error as soon as it's edited.
        $('#caseNumber').addEventListener('input', (e) => {
            const digits = e.target.value.replace(/\D+/g, '').slice(0, 10);
            if (digits !== e.target.value) e.target.value = digits;
        });
        Object.entries(FIELDS).forEach(([name, cfg]) => {
            $(cfg.input).addEventListener('input', () => setFieldError(name, ''));
            $(cfg.input).addEventListener('change', () => setFieldError(name, ''));
        });

        document.addEventListener('click', (e) => {
            if (e.target.closest('[data-retry-search]')) submitSearch();
            if (e.target.closest('[data-retry-history]')) loadQueryHistory({ showSkeleton: true });

            const again = e.target.closest('.history__btn');
            if (again) {
                $('#caseType').value = again.dataset.caseType;
                $('#caseNumber').value = again.dataset.caseNumber;
                $('#filingYear').value = again.dataset.filingYear;
                $('#search').scrollIntoView({ behavior: prefersReducedMotion() ? 'auto' : 'smooth' });
                submitSearch();
            }
        });

        $('#refreshHistory').addEventListener('click', async (e) => {
            const btn = e.currentTarget;
            btn.disabled = true;
            await Promise.all([loadQueryHistory({ showSkeleton: true }), loadStats()]);
            btn.disabled = false;
        });
    }

    // ---------------------------------------------------------------------- boot

    document.addEventListener('DOMContentLoaded', () => {
        initTheme();
        initNavbar();
        initDrawer();
        initModal();
        initSearchShortcuts();
        initForm();

        loadMode();
        loadCaseTypes();
        loadStats();
        loadQueryHistory({ showSkeleton: true });
    });
})();

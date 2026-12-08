'use strict';

(function () {
    const SEARCH_LABEL = '🔍 Search Case';
    let currentStats = {};

    // Escape any server-provided value before interpolating it into HTML.
    function escapeHtml(value) {
        return String(value ?? '')
            .replace(/&/g, '&amp;')
            .replace(/</g, '&lt;')
            .replace(/>/g, '&gt;')
            .replace(/"/g, '&quot;')
            .replace(/'/g, '&#39;');
    }

    // Only allow same-origin relative links or http(s) URLs in hrefs.
    function safeUrl(value) {
        const url = String(value ?? '');
        if (url.startsWith('/') && !url.startsWith('//')) return url;
        try {
            const parsed = new URL(url);
            if (parsed.protocol === 'http:' || parsed.protocol === 'https:') return parsed.href;
        } catch (_) { /* fall through */ }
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

    document.addEventListener('DOMContentLoaded', function () {
        const yearInput = document.getElementById('filingYear');
        const currentYear = new Date().getFullYear();
        yearInput.max = currentYear;
        yearInput.value = currentYear;

        document.getElementById('caseForm').addEventListener('submit', onSubmit);

        loadCaseTypes();
        loadStats();
        loadQueryHistory();
    });

    async function loadCaseTypes() {
        try {
            const result = await getJson('/api/case-types');
            if (!result.success) return;
            const select = document.getElementById('caseType');
            result.data.forEach(caseType => {
                const option = document.createElement('option');
                option.value = caseType.value;
                option.textContent = caseType.label;
                select.appendChild(option);
            });
        } catch (error) {
            showNotification('Could not load case types. Please refresh the page.', 'error');
        }
    }

    async function loadStats() {
        try {
            const result = await getJson('/api/stats');
            if (result.success) {
                currentStats = result.data;
                animateNumber('totalQueries', currentStats.total_queries || 0);
                animateNumber('successRate', currentStats.success_rate || 0, '%');
                animateNumber('uniqueCases', currentStats.unique_cases || 0);
                animateNumber('todayQueries', currentStats.today_queries || 0);
            }
        } catch (error) {
            console.error('Failed to load stats:', error);
        }
    }

    function animateNumber(elementId, target, suffix = '') {
        const element = document.getElementById(elementId);
        const start = parseInt(element.textContent, 10) || 0;
        const steps = 60;
        const increment = (target - start) / steps;
        if (increment === 0) {
            element.textContent = Math.floor(target) + suffix;
            return;
        }
        let current = start;
        let step = 0;
        const timer = setInterval(() => {
            step += 1;
            current += increment;
            if (step >= steps) {
                current = target;
                clearInterval(timer);
            }
            element.textContent = Math.floor(current) + suffix;
        }, 16);
    }

    async function onSubmit(e) {
        e.preventDefault();
        const data = Object.fromEntries(new FormData(e.target).entries());

        setLoadingState(true);
        try {
            const result = await getJson('/api/fetch-case', {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify(data),
            });

            if (result.success) {
                displayResults(result.data, result.source);
                showNotification('Case data fetched successfully!', 'success');
            } else {
                const message = result.error || 'Unknown error';
                displayError(message);
                showNotification('Failed to fetch case data: ' + message, 'error');
            }
            loadQueryHistory();
            loadStats();
        } catch (error) {
            const errorMsg = 'Network error: Please check your connection and try again.';
            displayError(errorMsg);
            showNotification(errorMsg, 'error');
        } finally {
            setLoadingState(false);
        }
    }

    function setLoadingState(loading) {
        const loadingEl = document.getElementById('loading');
        const searchBtn = document.getElementById('searchBtn');
        loadingEl.style.display = loading ? 'block' : 'none';
        searchBtn.disabled = loading;
        searchBtn.textContent = loading ? 'Searching...' : SEARCH_LABEL;
    }

    function displayResults(data, source) {
        const parties = data.parties || {};
        const orders = Array.isArray(data.orders) ? data.orders : [];
        const history = Array.isArray(data.case_history) ? data.case_history : [];

        const ordersHtml = orders.length ? orders.map(order => `
            <div class="order-item">
                <div class="order-date">${escapeHtml(order.date)}</div>
                <div class="order-type">${escapeHtml(order.type)}</div>
                <div class="order-description">${escapeHtml(order.description)}</div>
                <div>
                    <a href="${escapeHtml(safeUrl(order.pdf_link))}" class="download-link"
                       target="_blank" rel="noopener noreferrer">
                        📄 Download Document (${escapeHtml(order.pages || 'N/A')} pages)
                    </a>
                </div>
            </div>
        `).join('') : '<div class="no-data">No orders available.</div>';

        const timelineHtml = history.length ? history.map(event => `
            <div class="timeline-item">
                <div class="timeline-date">${escapeHtml(event.date)}</div>
                <div class="timeline-event">${escapeHtml(event.event)}</div>
            </div>
        `).join('') : '<div class="no-data">No history available.</div>';

        const badge = source === 'mock_data' ? '<span class="source-badge">Demo data</span>' : '';

        document.getElementById('resultsPanel').innerHTML = `
            <div class="case-header">
                <h2>📋 ${escapeHtml(data.case_number)} ${badge}</h2>
                <div class="status">Status: ${escapeHtml(data.status)} | ${escapeHtml(data.case_type_full)}</div>
            </div>

            <div class="case-info">
                <div class="info-box">
                    <h4>👥 Parties</h4>
                    <p><strong>Petitioner:</strong> ${escapeHtml(parties.petitioner)}</p>
                    <p><strong>Respondent:</strong> ${escapeHtml(parties.respondent)}</p>
                </div>

                <div class="info-box">
                    <h4>📅 Key Dates</h4>
                    <p><strong>Filing Date:</strong> ${escapeHtml(data.filing_date)}</p>
                    <p><strong>Next Hearing:</strong> ${escapeHtml(data.next_hearing)}</p>
                </div>

                <div class="info-box">
                    <h4>🏛️ Court Details</h4>
                    <p><strong>Judge:</strong> ${escapeHtml(data.judge)}</p>
                    <p><strong>Court:</strong> ${escapeHtml(data.court_number)}</p>
                </div>
            </div>

            <div class="tabs">
                <div class="tab-content">
                    <div id="orders">
                        <h3 class="section-title">📄 Orders &amp; Judgments</h3>
                        <div class="orders-grid">${ordersHtml}</div>
                    </div>
                    <div id="history">
                        <h3 class="section-title">⏳ Case History</h3>
                        <div class="timeline">${timelineHtml}</div>
                    </div>
                </div>
            </div>
        `;
    }

    function displayError(message) {
        const panel = document.getElementById('resultsPanel');
        panel.innerHTML = '';
        const div = document.createElement('div');
        div.className = 'error';
        div.textContent = message;
        panel.appendChild(div);
    }

    function showNotification(message, type = 'info') {
        const notification = document.createElement('div');
        notification.className = `notification ${type}`;
        notification.setAttribute('role', type === 'error' ? 'alert' : 'status');
        notification.textContent = message;
        document.body.appendChild(notification);
        setTimeout(() => notification.remove(), 5000);
    }

    async function loadQueryHistory() {
        try {
            const result = await getJson('/api/query-history?page=1&per_page=10');
            const container = document.getElementById('queryHistory');
            if (result.success && result.data.length > 0) {
                container.innerHTML = result.data.map(item => `
                    <div class="history-item">
                        <div>
                            <div class="history-case">${escapeHtml(item.case_type)} ${escapeHtml(item.case_number)}/${escapeHtml(item.filing_year)}</div>
                            <div class="history-time">${escapeHtml(new Date(item.timestamp).toLocaleString())}</div>
                        </div>
                        <div class="history-status">
                            <span class="${item.success ? 'status-success' : 'status-error'}">
                                ${item.success ? 'Success' : 'Failed'}
                            </span>
                        </div>
                    </div>
                `).join('');
            } else {
                container.innerHTML = '<div class="no-data">No recent queries.</div>';
            }
        } catch (error) {
            console.error('Failed to load query history:', error);
        }
    }
})();

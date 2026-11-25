(() => {
    const country = document.getElementById('id_country');
    const patronymic = document.getElementById('patronymic-field-group');
    const patronymicInput = document.getElementById('id_patronymic');
    const account = document.getElementById('account-access-field-group');

    function syncCountryFields(showErrors = false) {
        patronymic.hidden = Boolean(country.value && country.value !== 'UA');
        patronymicInput.disabled = patronymic.hidden;
        account.hidden = country.value !== 'UA' && !(showErrors && account.querySelector('[aria-invalid="true"]'));
        account.disabled = account.hidden;
    }

    syncCountryFields(true);
    country.addEventListener('change', () => syncCountryFields());

    function setupDatePicker(root) {
        const input = document.getElementById('id_birth_date');
        const toggle = root.querySelector('[data-date-picker-toggle]');
        const panel = root.querySelector('[data-date-picker-panel]');
        const month = root.querySelector('[data-date-month]');
        const year = root.querySelector('[data-date-year]');
        const previous = root.querySelector('[data-date-prev-month]');
        const next = root.querySelector('[data-date-next-month]');
        const grid = root.querySelector('[data-date-grid]');
        const locale = root.dataset.language;
        const monthFormatter = new Intl.DateTimeFormat(locale, {month: 'long'});
        const weekdayFormatter = new Intl.DateTimeFormat(locale, {weekday: 'short'});
        const dateFormatter = new Intl.DateTimeFormat(locale, {dateStyle: 'full'});
        const now = new Date();
        const today = new Date(now.getFullYear(), now.getMonth(), now.getDate());
        const firstDate = new Date(1900, 0, 1);
        const lastMonth = new Date(today.getFullYear(), today.getMonth(), 1);
        let view = new Date(2000, 0, 1);
        let selected = null;

        const pad = value => String(value).padStart(2, '0');
        const dateKey = date => date.getTime();

        function parseDate(value) {
            const parts = value.trim().match(/^(\d{1,2})\.(\d{1,2})\.(\d{4})$/)?.slice(1) ||
                value.trim().match(/^(\d{4})-(\d{1,2})-(\d{1,2})$/)?.slice(1).reverse();
            if (!parts) return null;
            const [day, monthNumber, yearNumber] = parts.map(Number);
            const parsed = new Date(yearNumber, monthNumber - 1, day);
            return parsed.getDate() === day && parsed.getMonth() === monthNumber - 1 &&
                parsed.getFullYear() === yearNumber && parsed >= firstDate && parsed <= today ? parsed : null;
        }

        function closePicker(restoreFocus = false) {
            panel.hidden = true;
            toggle.setAttribute('aria-expanded', 'false');
            if (restoreFocus) toggle.focus();
        }

        function renderCalendar(focusDate) {
            const viewYear = view.getFullYear();
            const viewMonth = view.getMonth();
            month.value = viewMonth;
            year.value = viewYear;
            previous.disabled = view <= firstDate;
            next.disabled = view >= lastMonth;
            for (const option of month.options) {
                option.disabled = viewYear === today.getFullYear() && Number(option.value) > today.getMonth();
            }

            const offset = (view.getDay() + 6) % 7;
            const active = focusDate || (selected?.getMonth() === viewMonth && selected?.getFullYear() === viewYear ? selected : view);
            const days = Array.from({length: 42}, (_, index) => {
                const date = new Date(viewYear, viewMonth, index - offset + 1);
                const button = document.createElement('button');
                button.type = 'button';
                button.className = 'btn btn-sm';
                button.textContent = date.getDate();
                button.dataset.day = dateKey(date);
                button.setAttribute('aria-label', dateFormatter.format(date));
                if (dateKey(date) === dateKey(today)) button.setAttribute('aria-current', 'date');
                if (dateKey(date) === selected?.getTime()) {
                    button.classList.add('btn-primary');
                    button.setAttribute('aria-pressed', 'true');
                } else {
                    button.classList.add('btn-light');
                    if (date.getMonth() !== viewMonth) button.classList.add('text-body-secondary');
                }
                button.disabled = date < firstDate || date > today;
                button.tabIndex = dateKey(date) === dateKey(active) ? 0 : -1;
                return button;
            });
            grid.replaceChildren(...days);
            if (focusDate) grid.querySelector('[tabindex="0"]')?.focus();
        }

        function showMonth(newYear, newMonth) {
            const requested = new Date(newYear, newMonth, 1);
            view = new Date(Math.min(Math.max(requested, firstDate), lastMonth));
            renderCalendar();
        }

        for (let index = 0; index < 12; index++) {
            month.add(new Option(monthFormatter.format(new Date(2000, index, 1)), index));
        }
        const weekdays = root.querySelector('[data-date-weekdays]');
        for (let day = 3; day <= 9; day++) {
            const label = document.createElement('span');
            label.textContent = weekdayFormatter.format(new Date(2000, 0, day));
            weekdays.append(label);
        }
        year.min = firstDate.getFullYear();
        year.max = today.getFullYear();
        toggle.hidden = false;

        toggle.addEventListener('click', () => {
            if (!panel.hidden) {
                closePicker();
                return;
            }
            selected = parseDate(input.value);
            if (selected) showMonth(selected.getFullYear(), selected.getMonth());
            else renderCalendar();
            panel.hidden = false;
            toggle.setAttribute('aria-expanded', 'true');
        });

        month.addEventListener('change', () => showMonth(view.getFullYear(), Number(month.value)));
        year.addEventListener('change', () => showMonth(year.valueAsNumber || view.getFullYear(), view.getMonth()));
        previous.addEventListener('click', () => showMonth(view.getFullYear(), view.getMonth() - 1));
        next.addEventListener('click', () => showMonth(view.getFullYear(), view.getMonth() + 1));

        grid.addEventListener('click', event => {
            if (!event.target.matches('[data-day]')) return;
            const date = new Date(Number(event.target.dataset.day));
            input.value = pad(date.getDate()) + '.' + pad(date.getMonth() + 1) + '.' + date.getFullYear();
            closePicker(true);
        });
        const arrowOffsets = {ArrowLeft: -1, ArrowRight: 1, ArrowUp: -7, ArrowDown: 7};
        grid.addEventListener('keydown', event => {
            const offset = arrowOffsets[event.key];
            if (!offset || !event.target.matches('[data-day]')) return;
            event.preventDefault();
            const date = new Date(Number(event.target.dataset.day));
            date.setDate(date.getDate() + offset);
            if (date < firstDate || date > today) return;
            view = new Date(date.getFullYear(), date.getMonth(), 1);
            renderCalendar(date);
        });

        root.querySelector('[data-date-clear]').addEventListener('click', () => {
            input.value = '';
            closePicker(true);
        });
        root.addEventListener('keydown', event => {
            if (event.key === 'Escape' && !panel.hidden) closePicker(true);
        });
        root.addEventListener('focusout', event => {
            if (event.relatedTarget && !root.contains(event.relatedTarget)) closePicker();
        });
        document.addEventListener('click', event => {
            if (!root.contains(event.target)) closePicker();
        });
    }

    setupDatePicker(document.querySelector('[data-date-picker]'));

    const search = document.getElementById('player-existence-search');
    const status = document.getElementById('player-existence-status');
    const results = document.getElementById('player-existence-results');
    let searchTimer;
    let searchController;

    async function searchPlayers(query, signal) {
        status.textContent = search.dataset.searching;
        try {
            const endpoint = new URL(search.dataset.searchUrl, window.location.origin);
            endpoint.searchParams.set('q', query);
            const response = await fetch(endpoint, {signal});
            if (!response.ok) throw new Error('Player search failed');
            const {results: players} = await response.json();
            if (signal.aborted) return;
            status.textContent = players.length ? search.dataset.found : search.dataset.noResults;
            for (const player of players.slice(0, 6)) {
                const profile = document.createElement('a');
                profile.className = 'list-group-item list-group-item-action';
                profile.href = '/player/' + encodeURIComponent(player.id);
                profile.target = '_blank';
                profile.rel = 'noopener';
                profile.textContent = player.text;
                results.append(profile);
            }
        } catch (error) {
            if (!signal.aborted) status.textContent = search.dataset.error;
        }
    }

    search.addEventListener('input', () => {
        clearTimeout(searchTimer);
        searchController?.abort();
        status.textContent = '';
        results.replaceChildren();
        const query = search.value.trim();
        if (query.length < 2) return;
        searchController = new AbortController();
        const {signal} = searchController;
        searchTimer = setTimeout(() => searchPlayers(query, signal), 250);
    });

    const form = document.getElementById('player-registration-form');
    const tokenInput = document.getElementById('id_autocaptcha_token');
    const submitButton = form.querySelector('[type="submit"]');

    if (form.dataset.autocaptchaKey) {
        form.addEventListener('submit', event => {
            event.preventDefault();
            if (submitButton.disabled) return;
            submitButton.disabled = true;
            tokenInput.value = '';
            const submit = () => HTMLFormElement.prototype.submit.call(form);
            if (typeof grecaptcha === 'undefined') {
                submit();
                return;
            }
            grecaptcha.ready(() => {
                grecaptcha.execute(form.dataset.autocaptchaKey, {action: form.dataset.autocaptchaAction})
                    .then(token => { tokenInput.value = token; })
                    .then(submit, submit);
            });
        });
    }
})();

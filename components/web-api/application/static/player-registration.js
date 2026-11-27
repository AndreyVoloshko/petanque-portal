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

(() => {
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
})();

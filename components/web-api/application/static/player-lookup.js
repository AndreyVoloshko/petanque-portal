(() => {
    function playerSearch(endpoint, render) {
        let timer;
        let controller;

        function cancel() {
            clearTimeout(timer);
            controller?.abort();
        }

        function search(value) {
            cancel();
            const query = value.trim();
            if (query.length < 2) {
                render('short', []);
                return;
            }

            const request = new AbortController();
            controller = request;
            render('searching', []);
            timer = setTimeout(async () => {
                try {
                    const url = new URL(endpoint, window.location.origin);
                    url.searchParams.set('q', query);
                    const response = await fetch(url, {signal: request.signal});
                    if (!response.ok) throw new Error('Player search failed');
                    const {results} = await response.json();
                    if (!request.signal.aborted) render(results.length ? 'found' : 'empty', results);
                } catch {
                    if (!request.signal.aborted) render('error', []);
                }
            }, 250);
        }

        return {search, cancel};
    }

    function bindSearchInput(input, onInput) {
        input.addEventListener('input', event => {
            if (!event.isComposing) onInput();
        });
        input.addEventListener('compositionend', onInput);
    }

    const lookup = document.getElementById('player-existence-search');
    if (lookup) {
        const status = document.getElementById('player-existence-status');
        const results = document.getElementById('player-existence-results');
        const messages = {...lookup.dataset, empty: lookup.dataset.noResults};
        const search = playerSearch(lookup.dataset.searchUrl, (state, players) => {
            status.textContent = messages[state] || '';
            results.replaceChildren();
            for (const player of players.slice(0, 6)) {
                const profile = document.createElement('a');
                profile.className = 'list-group-item list-group-item-action';
                profile.href = '/player/' + encodeURIComponent(player.id);
                profile.target = '_blank';
                profile.rel = 'noopener';
                profile.textContent = player.text;
                results.append(profile);
            }
        });
        bindSearchInput(lookup, () => search.search(lookup.value));
    }

    for (const picker of document.querySelectorAll('[data-roster-picker]')) {
        const form = picker.closest('form');
        const select = picker.parentElement.querySelector('select');
        const input = picker.querySelector('input');
        const clearButton = picker.querySelector('.roster-picker-clear');
        const panel = picker.querySelector('.roster-picker-panel');
        const status = panel.querySelector('[role="status"]');
        const list = panel.querySelector('[role="listbox"]');
        const messages = {
            short: form.dataset.searchShort,
            searching: form.dataset.searching,
            empty: form.dataset.noResults,
            error: form.dataset.searchError,
        };
        let matches = [];
        let activeIndex = -1;

        function highlight(index) {
            list.children[activeIndex]?.setAttribute('aria-selected', 'false');
            activeIndex = index;
            const option = list.children[index];
            if (!option) {
                input.removeAttribute('aria-activedescendant');
                return;
            }

            option.setAttribute('aria-selected', 'true');
            input.setAttribute('aria-activedescendant', option.id);
            const item = option.getBoundingClientRect();
            const bounds = panel.getBoundingClientRect();
            if (item.top < bounds.top) panel.scrollTop += item.top - bounds.top;
            if (item.bottom > bounds.bottom) panel.scrollTop += item.bottom - bounds.bottom;
        }

        const search = playerSearch(form.dataset.searchUrl, (state, players) => {
            highlight(-1);
            matches = players;
            status.textContent = messages[state] || '';
            status.hidden = !messages[state];
            list.replaceChildren(...players.map((player, index) => {
                const option = document.createElement('li');
                option.id = `${list.id}-${index}`;
                option.dataset.index = index;
                option.setAttribute('role', 'option');
                option.setAttribute('aria-selected', 'false');
                option.textContent = player.text;
                return option;
            }));
            panel.scrollTop = 0;
        });

        const header = document.querySelector('.portal-header');
        const viewport = window.visualViewport;
        function positionPanel() {
            const bounds = picker.getBoundingClientRect();
            const top = viewport?.offsetTop ?? 0;
            const bottom = top + (viewport?.height ?? document.documentElement.clientHeight);
            const roomBelow = bottom - bounds.bottom - 8;
            const roomAbove = bounds.top - Math.max(top, header?.getBoundingClientRect().bottom ?? 0) - 8;
            const above = roomBelow < 96 && roomAbove > roomBelow;
            panel.toggleAttribute('data-above', above);
            panel.style.setProperty('--roster-panel-room', `${Math.max(0, above ? roomAbove : roomBelow)}px`);
        }

        function updateSearch() {
            if (panel.hidden) {
                panel.hidden = false;
                input.setAttribute('aria-expanded', 'true');
                positionPanel();
                window.addEventListener('scroll', positionPanel, {passive: true});
                window.addEventListener('resize', positionPanel);
                viewport?.addEventListener('resize', positionPanel);
                viewport?.addEventListener('scroll', positionPanel);
            }
            search.search(input.value);
        }

        function syncSelection() {
            input.value = select.value ? select.selectedOptions[0].text : '';
            clearButton.hidden = !select.value;
        }

        function dismiss() {
            if (panel.hidden) return;
            search.cancel();
            highlight(-1);
            panel.hidden = true;
            input.setAttribute('aria-expanded', 'false');
            window.removeEventListener('scroll', positionPanel);
            window.removeEventListener('resize', positionPanel);
            viewport?.removeEventListener('resize', positionPanel);
            viewport?.removeEventListener('scroll', positionPanel);
            syncSelection();
        }

        function choose(index) {
            const player = matches[index];
            if (!player) return;
            select.replaceChildren(new Option('', ''), new Option(player.text, player.id, true, true));
            dismiss();
        }

        input.addEventListener('focus', updateSearch);
        input.addEventListener('click', () => {
            if (panel.hidden) updateSearch();
        });
        bindSearchInput(input, updateSearch);
        input.addEventListener('keydown', event => {
            if (event.isComposing) return;

            if (event.key === 'Escape' && !panel.hidden) {
                event.preventDefault();
                dismiss();
            } else if (event.key === 'Enter') {
                event.preventDefault();
                if (panel.hidden) updateSearch();
                else choose(Math.max(activeIndex, 0));
            } else if (event.key === 'ArrowDown' || event.key === 'ArrowUp') {
                event.preventDefault();
                if (panel.hidden) updateSearch();
                if (!matches.length) return;
                const next = event.key === 'ArrowDown' ? activeIndex + 1
                    : (activeIndex < 0 ? matches.length : activeIndex) - 1;
                highlight((next + matches.length) % matches.length);
            }
        });

        list.addEventListener('mousedown', event => event.preventDefault());
        list.addEventListener('click', event => {
            const option = event.target.closest('[data-index]');
            if (option) choose(Number(option.dataset.index));
        });
        picker.addEventListener('focusout', event => {
            if (!picker.contains(event.relatedTarget) || event.relatedTarget === clearButton) dismiss();
        });
        clearButton.addEventListener('click', () => {
            select.value = '';
            dismiss();
            syncSelection();
            input.focus({preventScroll: true});
            if (panel.hidden) updateSearch();
        });

        const description = select.getAttribute('aria-describedby');
        if (description) input.setAttribute('aria-describedby', description);
        select.labels[0].htmlFor = input.id;
        for (const link of form.querySelectorAll('.public-form-errors a')) {
            if (link.hash === '#' + select.id) link.hash = input.id;
        }
        syncSelection();
        select.hidden = true;
        picker.hidden = false;
    }
})();

from datetime import date, time
import json
from pathlib import Path
from unittest.mock import patch

from django.conf import settings
from django.test import TestCase, override_settings
from django.urls import reverse

from federation.models.tournament import Tournament


class TournamentCalendarTests(TestCase):
    def setUp(self):
        self.path = reverse('tournaments_calendar')
        self.enterContext(patch('django.utils.timezone.localdate', return_value=date(2026, 11, 29)))

    def create_tournament(
        self, name, start, end=None, start_time=time(10), processed=True, *, place='Kyiv', category='open', **fields,
    ):
        return Tournament.objects.create(
            name=name,
            category=category,
            format='swiko',
            place=place,
            start_date=start,
            start_time=start_time,
            end_date=end,
            is_processing_finished=processed,
            **fields,
        )

    def test_month_includes_all_days_of_a_competition_crossing_months(self):
        spanning = self.create_tournament('Crossing months', date(2024, 1, 31), date(2024, 2, 2))
        single = self.create_tournament('One day', date(2024, 2, 3))
        self.create_tournament('Hidden cancelled event', date(2024, 2, 2), processed=False)

        response = self.client.get(self.path, {'month': '2024-02'})

        self.assertEqual(response.status_code, 200)
        self.assertEqual(
            [(day['date'].day, [event.pk for event in day['events']])
             for day in response.context['event_days']],
            [(1, [spanning.pk]), (2, [spanning.pk]), (3, [single.pk])],
        )
        self.assertContains(response, 'data-date="2024-02-29"')
        self.assertContains(response, '?month=2024-01')
        self.assertContains(response, '?month=2024-03')
        self.assertContains(response, 'href="#calendar-day-2024-02-01"')
        self.assertContains(response, reverse('tournament', args=[spanning.pk]))

    def test_defaults_to_current_month_for_an_invalid_month_query(self):
        response = self.client.get(self.path, {'month': '2026-99', 'view': 'day'})
        self.assertEqual(response.context['calendar_view'], 'month')
        self.assertEqual(response.context['calendar_month'], date(2026, 11, 1))
        self.assertContains(response, 'calendar-cell-today')

    def test_month_navigation_handles_both_limits_of_the_date_range(self):
        first = self.client.get(self.path, {'month': '0001-01'})
        last = self.client.get(self.path, {'month': '9999-12'})

        self.assertIsNone(first.context['previous_month'])
        self.assertIsNone(last.context['next_month'])
        self.assertContains(last, 'data-date="9999-12-31"')

    def test_list_starts_in_current_month_and_preserves_order_across_pages(self):
        self.create_tournament('Previous month event', date(2026, 10, 31))
        first = self.create_tournament('First of the month', date(2026, 11, 1))
        morning = self.create_tournament('Morning', date(2026, 11, 29), start_time=time(9))
        later = self.create_tournament('Later', date(2026, 11, 29), start_time=time(13))
        same_time = self.create_tournament('Same time', date(2026, 11, 29), start_time=time(13))
        december = [self.create_tournament(f'Event {day}', date(2026, 12, day)) for day in range(1, 26)]

        params = {'view': 'list', 'month': '2026-10'}
        response = self.client.get(self.path, params)
        self.assertNotContains(response, 'Previous month event')
        self.assertContains(response, 'id="calendar-list-2026-11"')
        self.assertContains(response, 'id="calendar-list-2026-12"')
        self.assertContains(response, 'view=list&amp;month=2026-10&amp;page=2')
        self.assertContains(response, f'href="{self.path}?month=2026-10"')
        self.assertEqual(list(response.context['page_obj']), [first, morning, later, same_time, *december[:21]])

        second = self.client.get(self.path, {**params, 'page': 2})
        self.assertNotContains(second, 'id="calendar-list-2026-11"')
        self.assertContains(second, 'id="calendar-list-2026-12"')
        self.assertEqual(list(second.context['page_obj']), december[21:])

    def test_list_shows_empty_current_month_before_future_events(self):
        self.create_tournament('January cup', date(2027, 1, 10))
        self.client.cookies[settings.LANGUAGE_COOKIE_NAME] = 'en'

        response = self.client.get(self.path, {'view': 'list'})

        self.assertContains(response, 'No competitions this month.')
        self.assertContains(response, 'id="calendar-list-2026-11">November 2026</h2>')
        self.assertContains(response, 'id="calendar-list-2027-01">January 2027</h2>')
        self.assertNotContains(response, 'id="calendar-list-2026-12"')

    def test_calendar_modes_only_load_their_own_styles(self):
        for view in ('month', 'list'):
            with self.subTest(view=view):
                response = self.client.get(self.path, {'view': view})
                self.assertContains(response, '/static/vite/assets/calendar-')
                self.assertContains(response, '/static/vite/assets/bootstrap-icons-', count=1)
                self.assertNotContains(response, 'cdn.jsdelivr.net/npm/bootstrap-icons')
                for asset in ('style-v2.css', 'portal-ui.js', 'jquery', 'fullcalendar', 'calendar_full_calendar', 'calendar_moment'):
                    self.assertNotContains(response, asset)
                self.assertEqual('/static/vite/assets/list-ui-' in response.content.decode(), view == 'list')

    def test_built_icons_embed_font_for_cross_origin_stylesheets(self):
        vite_dir = Path(settings.BASE_DIR) / 'static' / 'vite'
        manifest = json.loads((vite_dir / 'manifest.json').read_text())
        stylesheet = vite_dir / manifest['.generated/bootstrap-icons.css']['file']
        css = stylesheet.read_text()
        self.assertIn('data:font/woff2;base64,', css)
        self.assertNotRegex(css, r'url\([^)]*\.woff2(?:[?#][^)]*)?\)')

    def test_language_switcher_displays_active_locale_and_preserves_calendar_view(self):
        self.client.cookies[settings.LANGUAGE_COOKIE_NAME] = 'uk'
        calendar_url = f'{self.path}?view=list&month=2026-11'
        response = self.client.get(calendar_url)

        self.assertContains(response, 'aria-label="UA — Перемкнути на англійську"')
        self.assertContains(response, 'class="flag-icon flag-icon-ua" aria-hidden="true"></span> UA')
        self.assertContains(response, 'name="language" type="hidden" value="en"')

        response = self.client.post(reverse('set_language'), {'language': 'en', 'next': calendar_url}, follow=True)

        self.assertEqual(response.redirect_chain, [(calendar_url, 302)])
        self.assertContains(response, 'aria-label="EN — Switch to Ukrainian"')
        self.assertContains(response, 'class="flag-icon flag-icon-gb" aria-hidden="true"></span> EN')
        self.assertContains(response, 'name="language" type="hidden" value="uk"')

    def test_calendar_list_formats_date_ranges_in_both_languages(self):
        self.create_tournament('Same month', date(2026, 11, 29), date(2026, 11, 30))
        self.create_tournament('Next year', date(2027, 11, 29), date(2027, 11, 30))
        self.create_tournament('Across months', date(2026, 11, 30), date(2026, 12, 1))
        self.create_tournament('Across years', date(2026, 12, 31), date(2027, 1, 1))
        self.create_tournament('One day', date(2027, 1, 2))

        for language, november, december, january in (
            ('uk', 'листопада', 'грудня', 'січня'),
            ('en', 'November', 'December', 'January'),
        ):
            with self.subTest(language=language):
                self.client.cookies[settings.LANGUAGE_COOKIE_NAME] = language
                response = self.client.get(self.path, {'view': 'list'})
                self.assertContains(
                    response,
                    '<time datetime="2026-11-29">29</time>'
                    f'–<time datetime="2026-11-30">30 {november}</time>',
                )
                self.assertContains(
                    response,
                    '<time datetime="2027-11-29">29</time>'
                    f'–<time datetime="2027-11-30">30 {november}</time>',
                )
                for iso_date, label in (
                    ('2026-11-30', f'30 {november}'),
                    ('2026-12-01', f'1 {december}'),
                    ('2026-12-31', f'31 {december} 2026'),
                    ('2027-01-01', f'1 {january} 2027'),
                    ('2027-01-02', f'2 {january}'),
                ):
                    self.assertContains(response, f'<time datetime="{iso_date}">{label}</time>')

    @override_settings(CURRENT_COUNTRY='UA')
    def test_calendar_displays_foreign_country_flags_from_fields_and_legacy_venues(self):
        self.create_tournament('Legacy international event', date(2026, 11, 4), country='UA', category='away', place='Франція')
        self.create_tournament('Recorded foreign country', date(2026, 11, 7), country='PL', place='Kraków')
        self.create_tournament('Domestic event', date(2026, 11, 10), country='UA')
        self.client.cookies[settings.LANGUAGE_COOKIE_NAME] = 'en'

        listing = self.client.get(self.path, {'view': 'list'})
        self.assertContains(listing, 'class="flag-icon flag-icon-fr" aria-hidden="true"></span> France')
        self.assertContains(listing, 'class="flag-icon flag-icon-pl" aria-hidden="true"></span> Kraków, Poland')
        calendar = listing.content.decode().split('<div class="calendar-page ', 1)[1]
        self.assertNotIn('class="flag-icon flag-icon-ua" aria-hidden="true"', calendar)

        month = self.client.get(self.path)
        self.assertContains(month, 'class="flag-icon flag-icon-fr" role="img" aria-label="France"')
        self.assertContains(month, 'class="flag-icon flag-icon-pl" role="img" aria-label="Poland"')
        self.assertNotContains(month, 'class="flag-icon flag-icon-ua" role="img"')

from datetime import date, time
from unittest.mock import patch

from django.test import TestCase
from django.urls import reverse

from federation.models.tournament import Tournament


class TournamentCalendarTests(TestCase):
    def setUp(self):
        self.path = reverse('tournaments_calendar')

    def create_tournament(self, name, start, end=None, start_time=time(10), processed=True):
        return Tournament.objects.create(
            name=name,
            category='open',
            format='swiko',
            place='Kyiv',
            start_date=start,
            start_time=start_time,
            end_date=end,
            is_processing_finished=processed,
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
        with patch('federation.views.calendar.timezone.localdate', return_value=date(2026, 11, 29)):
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

    def test_list_has_stable_newest_first_order_and_links_preserve_the_view(self):
        older = self.create_tournament('Older', date(2024, 1, 1))
        morning = self.create_tournament('Morning', date(2024, 1, 2), start_time=time(9))
        later = self.create_tournament('Later', date(2024, 1, 2), start_time=time(13))
        same_time = self.create_tournament('Same time', date(2024, 1, 2), start_time=time(13))
        self.create_tournament('Unprocessed old event', date(2024, 1, 5), processed=False)
        for day in range(3, 28):
            self.create_tournament(f'Event {day}', date(2024, 2, day))

        params = {'view': 'list', 'month': '2024-01'}
        response = self.client.get(self.path, params)
        self.assertContains(response, 'view=list&amp;month=2024-01&amp;page=2')
        self.assertContains(response, f'href="{self.path}?month=2024-01"')

        second = self.client.get(self.path, {**params, 'page': 2})
        self.assertEqual(
            [event.pk for event in second.context['page_obj']],
            [same_time.pk, later.pk, morning.pk, older.pk],
        )

    def test_calendar_modes_only_load_their_own_styles(self):
        for view in ('month', 'list'):
            with self.subTest(view=view):
                response = self.client.get(self.path, {'view': view})
                self.assertContains(response, '/static/vite/assets/calendar-')
                for asset in ('style-v2.css', 'portal-ui.js', 'jquery', 'fullcalendar'):
                    self.assertNotContains(response, asset)
                self.assertEqual('/static/vite/assets/list-ui-' in response.content.decode(), view == 'list')

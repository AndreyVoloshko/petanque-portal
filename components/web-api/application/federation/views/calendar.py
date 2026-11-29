from calendar import Calendar, monthrange
from collections import defaultdict
from datetime import date, timedelta
from urllib.parse import urlencode

from django.core.paginator import Paginator
from django.db.models import Q
from django.shortcuts import render
from django.urls import reverse
from django.utils import timezone
from django.utils.dates import WEEKDAYS_ABBR
from django.utils.translation import gettext as _

from federation.models.tournament import Tournament
from federation.utils.pagination import pagination_links


def _selected_month(value, today):
    try:
        return date.fromisoformat(f'{value}-01')
    except ValueError:
        return today.replace(day=1)


def _month_weeks(month, last_day, today):
    tournaments = Tournament.public_queryset().filter(
        Q(start_date__gte=month) | Q(end_date__gte=month),
        start_date__lte=last_day,
    ).order_by('start_date', 'start_time', 'pk')
    events_by_day = defaultdict(list)
    for tournament in tournaments:
        first = max(month, tournament.start_date)
        event_end = max(tournament.start_date, tournament.end_date or tournament.start_date)
        last = min(last_day, event_end)
        for day in range(first.day, last.day + 1):
            events_by_day[day].append(tournament)

    weeks = []
    for week in Calendar().monthdayscalendar(month.year, month.month):
        days = []
        for day in week:
            if not day:
                days.append(None)
                continue
            current_date = month.replace(day=day)
            days.append({
                'date': current_date,
                'is_today': current_date == today,
                'events': events_by_day[day],
            })
        weeks.append(days)
    return weeks


def tournaments_calendar(request):
    today = timezone.localdate()
    month = _selected_month(request.GET.get('month'), today)
    calendar_view = 'list' if request.GET.get('view') == 'list' else 'month'
    path = reverse('tournaments_calendar')
    month_param = month.isoformat()[:7]
    list_params = {'view': 'list', 'month': month_param}
    context = {
        'calendar_view': calendar_view,
        'calendar_month': month,
        'month_url': f'{path}?month={month_param}',
        'list_url': f'{path}?{urlencode(list_params)}',
    }

    if calendar_view == 'list':
        current_month = today.replace(day=1)
        tournaments = Tournament.public_queryset().filter(start_date__gte=current_month).order_by(
            'start_date', 'start_time', 'pk',
        )
        page = Paginator(tournaments, 25).get_page(request.GET.get('page'))
        context.update({
            'current_month': current_month,
            'page_obj': page,
            'pagination_summary': _('Показано %(start)s–%(end)s з %(total)s турнірів') % {
                'start': page.start_index(),
                'end': page.end_index(),
                'total': page.paginator.count,
            },
            **pagination_links(page, path, list_params),
        })
    else:
        last_day = month.replace(day=monthrange(month.year, month.month)[1])
        weeks = _month_weeks(month, last_day, today)
        context.update({
            'weekdays': WEEKDAYS_ABBR.values(),
            'weeks': weeks,
            'event_days': [day for week in weeks for day in week if day and day['events']],
            'previous_month': (month - timedelta(days=1)).replace(day=1) if month > date.min else None,
            'next_month': last_day + timedelta(days=1) if last_day < date.max else None,
        })

    return render(request, 'tournaments/calendar.html', context)

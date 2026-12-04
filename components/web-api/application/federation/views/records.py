from django.shortcuts import render
from django.utils.translation import gettext_lazy as _
from federation.models.record import Record


def records(request):
    return render(request, 'records/records.html', {
        'records': Record.objects.select_related('player__current_club', 'club__city'),
        'page_title': _("Ukrainian records"),
    })

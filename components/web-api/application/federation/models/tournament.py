from django.db import models
from django.utils import timezone
import datetime
import math

from datetime import date
import federation.config.rating as rating_config
from django.contrib import admin
from federation.storage import MediaStorage
from django.utils.translation import gettext_lazy as _
from federation.models.player import Player
from federation.models.team import Team
from django_countries.fields import CountryField
from django.conf import settings
from federation.admin_actions.tournament import recalculate_power, recalculate_ratings, finish_processing, erase_rating_points_and_powers, mark_as_ready_for_processing, full_power_and_rating_processing, erase_registration_dates
from federation.admin_mixins import RestrictedRelatedWidgetAdminMixin
from federation.audit_admin import RevertibleAuditAdminMixin
from federation.utils.tournament_names import get_tournament_display_name


# Tournaments
class Tournament(models.Model):
    AUTO_CANCEL_UNPROCESSED_DAYS = 30

    TYPE_CHOICES = (
        ('open', _('Open')),
        ('fpu', _('UPF')),
        ('away', _('International tournament')),
        ('other', _('Other')),
    )

    FORMAT_CHOICES = (
        ('swiss', _('Swiss system')),
        ('swiko', _('Swiss system + Knockout')),
        ('ko', _('Knockout')),
        ('each', _('Round robin')),
        ('tir', _('Shooting tournament')),
        ('mele', _('Super melee')),
    )

    name = models.CharField(_('name'), max_length=150)

    category = models.CharField(_('Category'), max_length=5, choices=TYPE_CHOICES)
    is_goes_to_rating = models.BooleanField(_('Rating tournament'), default=False)
    is_inclusive = models.BooleanField(_('Inclusive tournament'), default=False)
    is_ukrainian_league = models.BooleanField(_('Ukrainian Petanque League tournament'), default=False)
    is_b_tournament = models.BooleanField(_('B tournament'), default=False)
    requires_insurance = models.BooleanField(_('Insurance required'), default=False)
    is_ready_for_processing = models.BooleanField(_('Tournament is ready for processing'), default=False)

    total_number_of_teams = models.IntegerField(_('Total number of teams'), blank=True, null=True)

    rating_coefficient = models.FloatField(_('Rating coefficient'), default=1)
    power = models.DecimalField(_('Tournament power'), default=0, max_digits=19, decimal_places=4)

    place = models.CharField(_('Venue'), max_length=500)
    country = CountryField(blank_label=_('(select country)'), verbose_name="Країна", blank=True, null=True, default=settings.CURRENT_COUNTRY)

    start_date = models.DateField(_('Start date'), default=timezone.now)
    start_time = models.TimeField(_('Start time'), default=timezone.now)
    end_date = models.DateField(_('End date'), blank=True, null=True)

    date_registration_stop = models.DateTimeField(_('Registration deadline'), blank=True, null=True)
    number_of_players_in_team_min = models.IntegerField(_('Minimum number of players per team'), default=1)
    number_of_players_in_team_max = models.IntegerField(_('Number of players per team (including substitutes)'), default=1)
    format = models.CharField(_('Format'), max_length=5, choices=FORMAT_CHOICES)
    organizer_club = models.ForeignKey('Club', blank=True, verbose_name="Клуб організатор", on_delete=models.SET_NULL, null=True)
    terms = models.FileField(_('Regulations'), blank=True, null=True, storage=MediaStorage())
    teams_limit = models.IntegerField(_('Team limit'), default=100)
    fee = models.TextField(_('Fees'), blank=True, null=True)

    federation_delegat = models.ForeignKey('Player', blank=True, verbose_name="Делегат федерації",
                                           related_name='tournament_federation_delegat', on_delete=models.SET_NULL, null=True)

    main_organizer = models.ForeignKey('Player', blank=True, verbose_name="Головний організатор",
                                           related_name='tournament_main_organizer', on_delete=models.SET_NULL, null=True)

    arbiters = models.ManyToManyField(Player, through='ArbiterTournamentMembership', related_name='tournament_arbiters', blank=True)
    teams = models.ManyToManyField(Team, through='TeamTournamentMembership', related_name='tournament_teams', blank=True)
    notes = models.TextField(_('Notes'), blank=True, null=True)
    meta = models.TextField(_('Technical information for the draw'), blank=True, null=True)
    # Identifier of this tournament inside the external draw tool. Written only
    # through the authenticated API (see views/api.py); read-only in the admin.
    petanque_draw_id = models.TextField(_('Petanque draw ID'), blank=True, default='')

    final_notes = models.TextField(_('Notes for the final protocol'), blank=True, null=True)

    is_processing_finished = models.BooleanField(_('Tournament results processed'), default=False)

    def __str__(self):
        return self.get_name()

    def get_name(self):
        return self.name

    def get_display_name(self):
        return get_tournament_display_name(self)

    def get_max_players_per_team (self):
        if self.number_of_players_in_team_max:
            return self.number_of_players_in_team_max
        else:
            return self.number_of_players_in_team_min

    '''
        add team to current tournament
    '''
    def add_team(self, team, coach_id=None):
        new_team = TeamTournamentMembership(tournament=self, team=team, coach_id=coach_id)
        new_team.save()

    '''
        recalculate teams power
    '''
    def recalculate_power(self):
        if self.category == 'away':
            raise Exception("Закордонні турніри не беруть участі у рейтингу")

        if not self.is_ready_for_processing:
            raise Exception("Турнір не помічено як готовий до оправцювання")

        if self.is_processing_closed():
            raise Exception("Турнір вже закритий для опрацювання!")

        teams_count = self.get_teams_count()

        if teams_count <= 0:
            raise Exception("У турнірі не зареєстровано жожної команди!")

        # recalculate all teams power
        teams = self.get_teams()
        for team in teams:
            team.recalculate_power()

        # get top teams
        teams = self.get_teams()
        top_teams_needed = rating_config.RATING_TOURNAMENT_POWER_TEAMS_COUNT
        teams = teams[:top_teams_needed]

        # calculate new tournament power
        power = 0
        for team in teams:
            power += team.power

        power = power / top_teams_needed * self.number_of_players_in_team_min

        # save new power
        self.power = power
        self.save()

    '''
        recalculate teams power on registration
    '''
    def recalculate_power_on_registration(self):
        if self.category == 'away':
            return False

        if self.is_processing_closed():
            return False

        teams_count = self.get_teams_count()

        if teams_count <= 0:
            return False

        # recalculate all teams power
        teams = self.get_teams()
        for team in teams:
            team.recalculate_power()

        # get top teams
        teams = self.get_teams()
        top_teams_needed = rating_config.RATING_TOURNAMENT_POWER_TEAMS_COUNT
        teams = teams[:top_teams_needed]

        # calculate new tournament power
        power = 0
        for team in teams:
            power += team.power

        power = power / top_teams_needed

        # save new power
        self.power = power
        self.save()
        return True

    def recalculate_power_for_current_state(self):
        if self.category == 'away' or self.is_processing_closed():
            return False
        if self.is_ready_for_processing:
            self.recalculate_power()
            return True

        return self.recalculate_power_on_registration()

    '''
        Close tournament for processing and trigger player's rating recalculation
    '''
    def close_for_processing(self):
        if self.category == 'away':
            raise Exception("Закордонні турніри не беруть участі у рейтингу")

        if not self.is_ready_for_processing:
            raise Exception("Турнір не помічено як готовий до оправцювання")

        if self.is_processing_closed():
            raise Exception("Турнір вже закритий для опрацювання!")

        if not self.is_finished():
            raise Exception("Турнір ще не закінчився!")

        teams = self.get_teams()
        teams_count = self.get_teams_count()

        if teams_count <= 0:
            raise Exception("У турнірі повинна бути хоча б одна команда")

        if self.power <= 0:
            raise Exception("Сила турніру менша або дорівнює нулю. Перерахуйте її")

        self.is_processing_finished = True
        self.save()

        for team in teams:
            team.recalculate_ratings_for_players()

    '''
        recalculate teams rating points according to places
    '''
    def recalculate_ratings(self):
        if self.category == 'away':
            raise Exception("Закордонні турніри не беруть участі у рейтингу")

        if not self.is_ready_for_processing:
            raise Exception("Турнір не помічено як готовий до оправцювання")

        if self.is_processing_closed():
            raise Exception("Турнір вже закритий для опрацювання!")

        if not self.is_finished():
            raise Exception("Турнір ще не закінчився!")

        teams = self.get_teams()
        teams_count = self.get_teams_count()

        if teams_count <= 0:
            raise Exception("У турнірі повинна бути хоча б одна команда")

        if self.power <= 0:
            raise Exception("Сила турніру менша або дорівнює нулю. Перерахуйте її")

        basic_points = self.calculate_basic_points(teams_count)

        for team in teams:
            team_points = self.calculate_raw_team_rating_points(basic_points, team.place_min)

            team_rating_points = float(team_points) * self.rating_coefficient * float(self.power)

            team.rating_power = team_points
            team.rating_points = team_rating_points
            team.save()

    '''
    Return teams count
    '''
    def get_teams_count(self):
        if self.total_number_of_teams and self.total_number_of_teams > 0:
            return self.total_number_of_teams

        teams = self.get_teams()
        return teams.count()

    '''
    Reopen tournament and erase all powers and rating points
    '''
    def erase_rating_points_and_powers(self):
        if not self.is_finished():
            raise Exception("Турнір ще не закінчився!")

        teams = self.get_teams()
        teams_count = self.get_teams_count()

        if teams_count <= 0:
            raise Exception("У турнірі повинна бути хоча б одна команда")

        self.is_processing_finished = True
        self.is_ready_for_processing = False
        self.power = 0
        self.save()

        for team in teams:
            team.erase_rating_points_and_powers()

    def erase_registration_date(self):
        self.date_registration_stop = None
        self.save()


    '''
    Mark tournament as ready for processing
    '''
    def mark_as_ready_for_processing(self):
        self.is_processing_finished = False
        self.is_ready_for_processing = True
        self.save()

    '''
        calculate basic points first team gets for this tournament
    '''
    def calculate_basic_points(self, teams_count):
        basic_points = math.ceil(math.log(teams_count, 2))
        return basic_points

    '''
        calculate rating points based on basic number and team's place
    '''
    def calculate_raw_team_rating_points(self, basic_points, team_place):

        # 1st place gets basic points every time
        if team_place == 1:
            return basic_points

        # get place related to points should be calculated
        # 2 is related to 1
        # 3,4 are related to 2
        # 5-8 are related to 4 ... all of them are powers of 2
        closest_power_of_two = int(math.log(team_place, 2))

        # the place related to which current team will get points
        related_teams_place = int(math.pow(2, closest_power_of_two))

        if related_teams_place == team_place:
            closest_power_of_two -= 1
            related_teams_place = int(math.pow(2, closest_power_of_two))

        # team basic points = points of related team's place - 1
        team_basic_points = self.calculate_raw_team_rating_points(basic_points, related_teams_place)

        # now get the place team got related to related_place
        # examples:
        # 3 is number 1 related to 2nd
        # 4 is number 2 related to 2nd
        # 7 is number 3 related to 4th ...
        part_form_the_points = int(team_place % related_teams_place)
        if part_form_the_points == 0:
            part_form_the_points = related_teams_place

        # calculate team points
        team_points = team_basic_points - part_form_the_points / related_teams_place

        return team_points

    # is tournament closed for processing
    def is_processing_closed(self):
        return self.is_processing_finished

    # is tournament closed for processing
    def is_registration_opened(self):
        if self.date_registration_stop:
            return self.date_registration_stop >= timezone.now()
        else:
            return False

    # is tournament already began
    def is_began(self):
        return self.start_date < date.today()

    # is tournament already finished
    def is_finished(self):
        if not self.is_began():
            return False

        if self.end_date:
            return self.end_date < date.today()

        return True

    def get_finished_date(self):
        return self.end_date or self.start_date

    @classmethod
    def get_auto_cancel_cutoff_date(cls, today=None):
        if today is None:
            today = timezone.localdate()

        return today - datetime.timedelta(days=cls.AUTO_CANCEL_UNPROCESSED_DAYS)

    def is_auto_cancelled(self, today=None):
        if self.is_processing_finished:
            return False

        finished_date = self.get_finished_date()
        if not finished_date:
            return False

        return finished_date <= self.get_auto_cancel_cutoff_date(today)

    @classmethod
    def exclude_auto_cancelled(cls, queryset, today=None):
        cutoff_date = cls.get_auto_cancel_cutoff_date(today)
        return queryset.exclude(
            models.Q(is_processing_finished=False, end_date__lte=cutoff_date) |
            models.Q(is_processing_finished=False, end_date__isnull=True, start_date__lte=cutoff_date)
        )

    @classmethod
    def public_queryset(cls):
        return cls.exclude_auto_cancelled(cls.objects.all())

    def get_teams(self):
        return TeamTournamentMembership.objects.filter(tournament=self).order_by('-power')

    @classmethod
    def get_list(self, date_filter=None, type_filter=None, custom_order=None):
        now = datetime.datetime.now()

        tournaments = self.public_queryset()

        if date_filter == 'past':
            #tournaments = tournaments.filter(start_date__year=now.year)
            tournaments = tournaments.filter(start_date__lte=now)
        elif date_filter == 'future':
            today = timezone.localdate()
            tournaments = tournaments.filter(
                models.Q(start_date__gte=today) | models.Q(end_date__gte=today)
            )
        elif date_filter and date_filter.is_integer():
            tournaments = tournaments.filter(start_date__year=date_filter)

        if type_filter == 'rating':
            tournaments = tournaments.filter(is_goes_to_rating=True)
        if type_filter == 'non_rating':
            tournaments = tournaments.exclude(category='away').filter(is_goes_to_rating=False)
        elif type_filter == 'away':
            tournaments = tournaments.filter(category='away')
        elif type_filter == 'b':
            tournaments = tournaments.filter(is_b_tournament=True)
        elif type_filter == 'liga':
            tournaments = tournaments.filter(is_ukrainian_league=True)
        elif type_filter == 'except_b':
            tournaments = tournaments.filter(is_b_tournament=False)

        order = '-start_date'
        if custom_order is not None:
            order = custom_order

        elif date_filter == 'future':
            order = 'start_date'

        return tournaments.order_by(order)

    @classmethod
    def get_list_by_dates_range(self, start_date=None, end_date=None):
        tournaments = self.public_queryset()

        if start_date:
            tournaments = tournaments.filter(start_date__gte=start_date)

        if end_date:
            tournaments = tournaments.filter(start_date__lte=end_date)

        return tournaments.order_by('-start_date')

    @classmethod
    def get_list_by_player(self, player, date_filter=None, type_filter=None):
        now = datetime.datetime.now()

        tournaments = self.public_queryset()

        user_teams = Team.get_list_by_player(player=player)
        tournaments = tournaments.filter(teamtournamentmembership__team__in=user_teams)

        if date_filter == 'past':
            #tournaments = tournaments.filter(start_date__year=now.year)
            tournaments = tournaments.filter(start_date__lte=now)
        elif date_filter == 'future':
            tournaments = tournaments.filter(start_date__gte=now)
        elif date_filter and date_filter.is_integer():
            tournaments = tournaments.filter(start_date__year=date_filter)

        if type_filter == 'rating':
            tournaments = tournaments.filter(is_goes_to_rating=True)
        elif type_filter == 'away':
            tournaments = tournaments.filter(category='away')
        elif type_filter == 'b':
            tournaments = tournaments.filter(is_b_tournament=True)
        elif type_filter == 'non':
            tournaments = tournaments.filter(is_goes_to_rating=False)
            tournaments = tournaments.filter(is_b_tournament=False)
        elif type_filter == 'except_b':
            tournaments = tournaments.filter(is_b_tournament=False).exclude(category="away")

        return tournaments.order_by('-start_date')

    def get_team_which_contains_player(self, player):
        user_teams = Team.get_list_by_player(player=player)
        try:
            user_tournament_team = TeamTournamentMembership.objects.get(tournament=self, team__in=user_teams)
        except TeamTournamentMembership.DoesNotExist:
            user_tournament_team = None

        return user_tournament_team

    def can_manage_organizers(self, user):
        return getattr(user, 'is_authenticated', False) and (
            user.is_superuser
            or (self.main_organizer_id is not None and self.main_organizer.user_id == user.pk)
        )

    def is_user_has_admin_access_to_tournament(self, user):
        return not self.is_processing_closed() and self.can_manage_organizers(user)

    def can_manage_team_registrations(self, user):
        if not getattr(user, 'is_authenticated', False) or self.is_processing_closed():
            return False
        return self.can_manage_organizers(user) or OrganizerTournamentMembership.objects.filter(
            tournament=self, organizer__user=user, role=OrganizerTournamentMembership.ORGANIZER,
        ).exists()

    class Meta:
        verbose_name = 'Турнір'
        verbose_name_plural = 'Турніри'


# Teams to Tournaments relation
class TeamTournamentMembership(models.Model):
    tournament = models.ForeignKey(Tournament, on_delete=models.CASCADE, verbose_name="Турнір", null=True)
    team = models.ForeignKey(Team, on_delete=models.CASCADE, verbose_name="Команда", null=True)
    coach = models.ForeignKey(
        Player, on_delete=models.SET_NULL, null=True, blank=True,
        verbose_name=_('Coach'), related_name='coached_team_memberships',
    )
    place_min = models.IntegerField(_('Place'), default=0)
    place_max = models.IntegerField(_('Place (maximum)'), default=0)
    date_registration = models.DateField(_('Registration date'), default=timezone.now)

    rating_points = models.DecimalField(_('Rating points for tournament'), default=0, max_digits=19, decimal_places=4)
    rating_power = models.DecimalField(_('Rating power for tournament'), default=0, max_digits=19, decimal_places=4)

    power = models.DecimalField(_('Team power'), default=0, max_digits=19, decimal_places=4)

    def recalculate_power(self):
        players = list(self.team.players.all()) if self.team_id else []
        power = 0
        for player in players:
            if self.tournament.is_b_tournament:
                power += player.current_power_b
            elif self.tournament.is_inclusive:
                power += player.current_power_inclusive
            else:
                power += player.current_power

        self.power = power / len(players) if players else 0
        self.save(update_fields=['power'])

    def recalculate_ratings_for_players(self):
        for player in self.team.players.all():
            player.recalculate_ratings()

    def erase_rating_points_and_powers(self):
        self.rating_points = 0
        self.rating_power = 0
        self.power = 0
        self.save()

    def can_remove_own_registration(self, user):
        return (
            getattr(user, 'is_authenticated', False)
            and not self.tournament.is_finished()
            and self.team_id is not None
            and any(player.user_id == user.pk for player in self.team.players.all())
        )

    def is_user_has_admin_access_to_team(self, user):
        return (
            self.tournament.can_manage_organizers(user)
            or self.tournament.can_manage_team_registrations(user)
            or self.can_remove_own_registration(user)
        )

    class Meta:
        verbose_name = 'Команди турніру'
        verbose_name_plural = 'Команди турніру'


# Arbiters to Tournaments relation
class ArbiterTournamentMembership(models.Model):
    tournament = models.ForeignKey(Tournament, on_delete=models.CASCADE, verbose_name="Турнір", null=True)
    arbiter = models.ForeignKey(Player, on_delete=models.CASCADE, verbose_name="Арбітр", null=True)
    is_main_arbiter = models.BooleanField(_('Head arbiter'), default=False)

    class Meta:
        verbose_name = 'Арбітри турніру'
        verbose_name_plural = 'Арбітри турніру'


# Organizers to Tournaments relation
class OrganizerTournamentMembership(models.Model):
    ORGANIZER = 'organizer'
    ROLES = (
        (ORGANIZER, _('Organizer')),
    )
    tournament = models.ForeignKey(Tournament, on_delete=models.CASCADE, verbose_name="Турнір", null=True)
    organizer = models.ForeignKey(Player, on_delete=models.CASCADE, verbose_name="Організатор", null=True)
    role = models.CharField(_('Role'), max_length=50, choices=ROLES, default=ORGANIZER)

    class Meta:
        unique_together = ('tournament', 'organizer')
        verbose_name = 'Організатор турніру'
        verbose_name_plural = 'Організатори турніру'


class OrganizerTournamentMembershipInline(RestrictedRelatedWidgetAdminMixin, admin.TabularInline):
    model = OrganizerTournamentMembership
    extra = 0
    autocomplete_fields = ['organizer']

    class Meta:
        verbose_name = 'Організатори турніру'
        verbose_name_plural = 'Організатори турніру'


# Classes for admin
class ArbiterTournamentMembershipInline(RestrictedRelatedWidgetAdminMixin, admin.TabularInline):
    model = ArbiterTournamentMembership
    extra = 0
    autocomplete_fields = ['arbiter']

    class Meta:
        verbose_name = 'Арбітри турніру'
        verbose_name_plural = 'Арбітри турніру'


# Classes for admin
class TeamsTournamentMembershipInline(RestrictedRelatedWidgetAdminMixin, admin.TabularInline):
    model = TeamTournamentMembership
    extra = 0
    autocomplete_fields = ['team', 'coach']

    class Meta:
        verbose_name = 'Команди турніру'
        verbose_name_plural = 'Команди турніру'


class ArbiterTeamTournamentAdminInline(RestrictedRelatedWidgetAdminMixin, RevertibleAuditAdminMixin, admin.ModelAdmin):
    inlines = (OrganizerTournamentMembershipInline, ArbiterTournamentMembershipInline, TeamsTournamentMembershipInline,)
    search_fields = (
        'id',
        'name',
        'category',
        'organizer_club__name',
        'number_of_players_in_team_min',
        'start_date',
        'date_registration_stop',
    )
    list_per_page = 25
    list_display = [
        'id',
        'name',
        'start_date',
        'category',
        'country',
        'power',
        'rating_coefficient',
        'is_goes_to_rating',
        'is_b_tournament',
        'is_inclusive',
        'requires_insurance',
        'is_ready_for_processing',
        'is_processing_finished',
    ]
    autocomplete_fields = ['organizer_club', 'federation_delegat', 'main_organizer']
    # Owned by the external draw tool; visible here but only writable via the API.
    readonly_fields = ('petanque_draw_id',)

    actions = [recalculate_power,
               recalculate_ratings,
               finish_processing,
               erase_rating_points_and_powers,
               mark_as_ready_for_processing,
               full_power_and_rating_processing,
               erase_registration_dates]

    def get_form(self, request, obj=None, change=False, **kwargs):
        form = super().get_form(request, obj, change=change, **kwargs)
        if obj is None:
            form.base_fields['main_organizer'].required = True
        return form

    def save_formset(self, request, form, formset, change):
        team_memberships_changed = (
            formset.model is TeamTournamentMembership and
            any(inline_form.has_changed() for inline_form in formset.forms)
        )

        super().save_formset(request, form, formset, change)

        tournament = form.instance
        if team_memberships_changed and not tournament.is_processing_closed():
            tournament.recalculate_power_for_current_state()

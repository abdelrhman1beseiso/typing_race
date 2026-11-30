import random
import string
import httpx

from django.contrib.auth import login
from django.contrib.auth.forms import UserCreationForm
from django.contrib.auth.models import User
from django.http import JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.db import transaction
from django.db.models import Count, Max
from django.utils import timezone
from datetime import timedelta
from django.views.decorators.http import require_GET, require_POST

from .models import RaceParticipant, RaceSession, TypingResult

# Faster than any sustained human typing; progress claiming more than this is capped.
MAX_WPM = 250
# Results below this accuracy do not count for leaderboards.
LEADERBOARD_MIN_ACCURACY = 85


QUOTE_API_URL = 'https://dummyjson.com/quotes/random'
QUOTE_FALLBACK = (
    'Take a breath, find your rhythm, and keep moving forward. Each careful step gives you '
    'a little more confidence, and every new attempt is a chance to discover what you can do.'
)
# Bundled pool used when the quote API is unreachable (e.g. outbound limits on free hosting),
# so every room still gets a varied, typeable passage.
FALLBACK_QUOTES = [
    QUOTE_FALLBACK,
    'Speed is a side effect of accuracy. Keep your eyes on the text, let your fingers rest on the '
    'home row, and trust the movements you have practiced a hundred times before.',
    'A good programmer reads code more often than they write it, so clear names, small functions, '
    'and honest comments are gifts you leave for the next person who opens the file.',
    'The quiet hour before sunrise is the best time to practice. The streets are empty, the tea is '
    'warm, and every keystroke sounds like a small promise kept to yourself.',
    'Do not chase the fastest score on your first try. Build a steady pace, fix mistakes calmly, '
    'and you will notice the numbers climbing without forcing them upward.',
    'Every large project begins as a list of small, boring tasks. Finish one, then the next, and '
    'one day you look up to find that the impossible thing is simply done.',
    'Learning to type without looking feels slow for a week, awkward for a month, and then '
    'suddenly natural, as if your hands had always known where every key was waiting.',
    'Teachers often say that mistakes are proof you are trying. The trick is to notice each one, '
    'correct it without frustration, and carry the lesson into the very next sentence.',
    'Rain tapped against the window while the old keyboard clicked in reply, two rhythms meeting '
    'in the dark room until the final page of the report was finally finished.',
    'Good teams share knowledge freely. When someone asks a question, answer with patience, '
    'because the time you spend explaining today saves everyone hours tomorrow.',
    'Olive trees grow slowly and live for centuries. They remind us that patient, steady effort '
    'can outlast storms, droughts, and every season that tries to break it.',
    'Before you deploy, run the tests, read the logs, and check the settings twice. A careful '
    'minute at the start can prevent a long night of fixing things in production.',
    'Focus is a muscle. Put the phone away, close the extra tabs, and give one task your full '
    'attention for twenty minutes; you may be surprised by how much gets done.',
    'The best way to improve is to measure honestly. Track your speed and accuracy, celebrate '
    'small gains, and remember that consistency matters more than a single lucky run.',
]
_TYPEABLE = str.maketrans({
    '‘': "'", '’': "'", '“': '"', '”': '"', '–': '-', '—': '-',
    '…': '...', ' ': ' ',
})


def clean_quote(text):
    """Normalise curly quotes, dashes and whitespace so every character can be typed."""
    return ' '.join(str(text).translate(_TYPEABLE).split())[:1000]


def fetch_random_quote():
    """Fetch one quote from DummyJSON, using the bundled pool if it is unavailable."""
    try:
        response = httpx.get(QUOTE_API_URL, timeout=4.0)
        response.raise_for_status()
        payload = response.json()
        quote = clean_quote(payload.get('quote', ''))
        author = clean_quote(payload.get('author', ''))[:120]
        if not quote:
            raise ValueError('The quote API returned an empty quote.')
        return quote, author
    except (httpx.HTTPError, ValueError, TypeError, AttributeError):
        return random.choice(FALLBACK_QUOTES), ''


def index(request):
    return render(request, 'core/index.html')


@require_GET
def random_quote(request):
    quote, author = fetch_random_quote()
    return JsonResponse({'quote': quote, 'author': author})


@require_POST
def signup(request):
    form = UserCreationForm(request.POST)
    if form.is_valid():
        user = form.save()
        login(request, user)
        return redirect('index')
    return render(request, 'core/index.html', {'signup_errors': form.errors.get_json_data()})


def _participant_identity(request, requested_name=''):
    if not request.session.session_key:
        request.session.create()
    name = request.user.username if request.user.is_authenticated else requested_name.strip()
    if not name:
        name = 'Guest-' + ''.join(random.choices(string.digits, k=4))
    return request.session.session_key, name[:32]


@require_POST
def create_race(request):
    session_key, name = _participant_identity(request, request.POST.get('name', ''))
    quote = clean_quote(request.POST.get('quote', ''))
    if not quote:
        quote, _ = fetch_random_quote()
    race = RaceSession.objects.create(code=RaceSession.new_code(), quote=quote)
    RaceParticipant.objects.create(race=race, session_key=session_key, display_name=name,
                                   user=request.user if request.user.is_authenticated else None,
                                   is_host=True)
    return JsonResponse({'code': race.code, 'quote': race.quote, 'name': name})


@require_POST
def join_race(request, code):
    race = get_object_or_404(RaceSession, code=code.upper())
    if race.started_at is not None:
        return JsonResponse({'error': 'This race has already started.'}, status=409)
    session_key, name = _participant_identity(request, request.POST.get('name', ''))
    participant, created = RaceParticipant.objects.get_or_create(
        race=race, session_key=session_key,
        defaults={'display_name': name, 'user': request.user if request.user.is_authenticated else None},
    )
    if not created and participant.finished_at is None:
        participant.display_name = name
        participant.save(update_fields=['display_name'])
    return JsonResponse({'code': race.code, 'quote': race.quote, 'name': participant.display_name})


@require_GET
def race_state(request, code):
    race = get_object_or_404(RaceSession, code=code.upper())
    now = timezone.now()
    starts_at = race.started_at
    participants = list(race.participants.order_by('-progress', 'joined_at'))
    # Finishers first, in the order they crossed the line; everyone else by progress.
    participants.sort(key=lambda p: (p.finished_at is None, p.finished_at or now))
    places = {p.pk: i + 1 for i, p in enumerate(x for x in participants if x.finished_at)}
    return JsonResponse({
        'code': race.code, 'quote': race.quote,
        'started': bool(starts_at and starts_at <= now),
        'starts_at': int(starts_at.timestamp() * 1000) if starts_at else None,
        'can_start': bool(starts_at is None and request.session.session_key and race.participants.filter(
            session_key=request.session.session_key, is_host=True).exists()),
        'participant_count': len(participants),
        'participants': [{'name': p.display_name, 'progress': p.progress, 'wpm': p.wpm,
                          'accuracy': p.accuracy, 'finished': p.finished_at is not None,
                          'place': places.get(p.pk)}
                         for p in participants],
    })


@require_POST
def start_race(request, code):
    key = request.session.session_key
    if not key:
        return JsonResponse({'error': 'Join this room before starting it.'}, status=403)
    with transaction.atomic():
        race = get_object_or_404(RaceSession.objects.select_for_update(), code=code.upper())
        host = race.participants.filter(session_key=key, is_host=True).exists()
        if not host:
            return JsonResponse({'error': 'Only the room host can start this race.'}, status=403)
        if race.started_at is None:
            race.started_at = timezone.now() + timedelta(seconds=5)
            race.save(update_fields=['started_at'])
    return JsonResponse({
        'ok': True,
        'starts_at': int(race.started_at.timestamp() * 1000),
        'started': race.started_at <= timezone.now(),
    })


@require_POST
def change_race_quote(request, code):
    key = request.session.session_key
    if not key:
        return JsonResponse({'error': 'Join this room before changing its quote.'}, status=403)
    with transaction.atomic():
        race = get_object_or_404(RaceSession.objects.select_for_update(), code=code.upper())
        host = race.participants.filter(session_key=key, is_host=True).exists()
        if not host:
            return JsonResponse({'error': 'Only the room host can change this quote.'}, status=403)
        if race.started_at is not None:
            return JsonResponse({'error': 'The quote is locked once the race starts.'}, status=409)
        race.quote, _ = fetch_random_quote()
        race.save(update_fields=['quote'])
    return JsonResponse({'ok': True, 'quote': race.quote})


@require_POST
def update_progress(request, code):
    race = get_object_or_404(RaceSession, code=code.upper())
    key, _ = _participant_identity(request)
    participant = get_object_or_404(RaceParticipant, race=race, session_key=key)
    now = timezone.now()
    if race.started_at is None or race.started_at > now:
        return JsonResponse({'error': 'The host has not started this race yet.'}, status=409)
    try:
        progress = max(0, min(100, int(request.POST.get('progress', '0'))))
        wpm = max(0, min(MAX_WPM, int(request.POST.get('wpm', '0'))))
        accuracy = max(0, min(100, int(request.POST.get('accuracy', '0'))))
    except (TypeError, ValueError):
        return JsonResponse({'error': 'Invalid race stats.'}, status=400)

    saved = False
    if participant.finished_at is None:
        # The browser reports its own progress, so cap it at what a human could have typed so far.
        elapsed = max((now - race.started_at).total_seconds(), 0.001)
        quote_length = max(len(race.quote), 1)
        reachable = int(MAX_WPM * 5 * elapsed / 60 / quote_length * 100)
        progress = max(participant.progress, min(progress, reachable))
        participant.progress, participant.wpm, participant.accuracy = progress, wpm, accuracy
        fields = ['progress', 'wpm', 'accuracy']
        if progress == 100:
            # The official speed is measured by the server: whole quote over time since "go".
            participant.wpm = min(MAX_WPM, round(quote_length / 5 / (elapsed / 60)))
            participant.finished_at = now
            fields.append('finished_at')
        participant.save(update_fields=fields)
        if participant.finished_at and participant.user_id:
            TypingResult.objects.create(
                user_id=participant.user_id, race=race, wpm=participant.wpm, accuracy=participant.accuracy,
                duration_ms=int(elapsed * 1000), quote_length=min(quote_length, 32767),
            )
            saved = True
    return JsonResponse({'ok': True, 'finished': participant.finished_at is not None,
                         'progress': participant.progress, 'wpm': participant.wpm, 'saved': saved})


def _leaderboard(since=None):
    results = TypingResult.objects.filter(accuracy__gte=LEADERBOARD_MIN_ACCURACY)
    if since is not None:
        results = results.filter(created_at__gte=since)
    rows = (results.values('user__username')
            .annotate(best=Max('wpm'), races=Count('id'))
            .order_by('-best', 'user__username')[:10])
    return [{'name': r['user__username'], 'wpm': r['best'], 'races': r['races']} for r in rows]


@require_GET
def leaderboard(request):
    return JsonResponse({
        'week': _leaderboard(timezone.now() - timedelta(days=7)),
        'all': _leaderboard(),
        'min_accuracy': LEADERBOARD_MIN_ACCURACY,
    })


@require_GET
def my_stats(request):
    if not request.user.is_authenticated:
        return JsonResponse({'signed_in': False})
    results = TypingResult.objects.filter(user=request.user)
    recent = list(results.order_by('-created_at')[:20])[::-1]
    totals = results.aggregate(best=Max('wpm'), races=Count('id'))
    return JsonResponse({
        'signed_in': True,
        'name': request.user.username,
        'best': totals['best'] or 0,
        'races': totals['races'],
        'average': round(sum(r.wpm for r in recent) / len(recent)) if recent else 0,
        'recent': [{'wpm': r.wpm, 'accuracy': r.accuracy, 'at': int(r.created_at.timestamp() * 1000)}
                   for r in recent],
    })

from django.contrib.auth.models import User
from django.test import TestCase
from django.utils import timezone
from datetime import timedelta
import httpx
from unittest.mock import patch

from django.core.management import call_command
from io import StringIO

from .models import RaceParticipant, RaceSession, TypingResult
from .views import MAX_WPM


class RaceFlowTests(TestCase):
    def create_room(self):
        return self.client.post('/race/create/', {'name': 'Guest One', 'quote': 'Race quote'} )

    def test_guest_can_create_race_and_room_is_isolated(self):
        first = self.create_room()
        self.assertEqual(first.status_code, 200)
        code = first.json()['code']
        self.assertEqual(first.json()['quote'], 'Race quote')
        self.assertEqual(RaceSession.objects.count(), 1)
        self.assertEqual(RaceParticipant.objects.filter(race__code=code).count(), 1)

        second_client = self.client_class()
        second = second_client.post(f'/race/{code}/join/', {'name': 'Guest Two'})
        self.assertEqual(second.status_code, 200)
        self.assertEqual(RaceParticipant.objects.filter(race__code=code).count(), 2)
        other = second_client.post('/race/create/', {'name': 'Guest Two', 'quote': 'Other quote'})
        self.assertNotEqual(code, other.json()['code'])
        self.assertEqual(RaceParticipant.objects.filter(race__code=other.json()['code']).count(), 1)

    def test_progress_is_saved_and_visible_to_room(self):
        code = self.create_room().json()['code']
        self.assertEqual(self.client.post(f'/race/{code}/progress/', {
            'progress': 1, 'wpm': 1, 'accuracy': 1,
        }).status_code, 409)
        started = self.client.post(f'/race/{code}/start/')
        self.assertEqual(started.status_code, 200)
        self.assertGreater(started.json()['starts_at'], int(timezone.now().timestamp() * 1000))
        self.assertEqual(self.client.post(f'/race/{code}/progress/', {
            'progress': 2, 'wpm': 2, 'accuracy': 2,
        }).status_code, 409)
        RaceSession.objects.filter(code=code).update(started_at=timezone.now() - timedelta(seconds=1))
        response = self.client.post(f'/race/{code}/progress/', {'progress': 50, 'wpm': 42, 'accuracy': 96})
        self.assertEqual(response.status_code, 200)
        state = self.client.get(f'/race/{code}/state/').json()
        self.assertTrue(state['started'])
        self.assertEqual(state['participants'][0]['progress'], 50)
        self.assertEqual(state['participants'][0]['wpm'], 42)

    def test_progress_is_bounded_and_invalid_data_rejected(self):
        code = self.create_room().json()['code']
        self.client.post(f'/race/{code}/start/')
        RaceSession.objects.filter(code=code).update(started_at=timezone.now() - timedelta(seconds=1))
        response = self.client.post(f'/race/{code}/progress/', {'progress': 999, 'wpm': 5000, 'accuracy': -2})
        self.assertEqual(response.status_code, 200)
        participant = RaceParticipant.objects.get(race__code=code)
        self.assertEqual((participant.progress, participant.accuracy), (100, 0))
        # The finishing speed is measured by the server, not taken from the browser.
        self.assertLessEqual(participant.wpm, MAX_WPM)
        self.assertGreater(participant.wpm, 0)
        self.assertTrue(response.json()['finished'])
        invalid = self.client.post(f'/race/{code}/progress/', {'progress': 'bad'})
        self.assertEqual(invalid.status_code, 400)

    def test_host_starts_room_and_joiners_wait(self):
        code = self.create_room().json()['code']
        joiner = self.client_class()
        self.assertEqual(joiner.post(f'/race/{code}/join/', {'name': 'Guest Two'}).status_code, 200)
        joiner_state = joiner.get(f'/race/{code}/state/').json()
        self.assertFalse(joiner_state['started'])
        self.assertFalse(joiner_state['can_start'])
        self.assertTrue(self.client.get(f'/race/{code}/state/').json()['can_start'])
        self.assertEqual(joiner.post(f'/race/{code}/start/').status_code, 403)
        started = self.client.post(f'/race/{code}/start/')
        self.assertEqual(started.status_code, 200)
        waiting_state = joiner.get(f'/race/{code}/state/').json()
        self.assertFalse(waiting_state['started'])
        self.assertEqual(waiting_state['starts_at'], started.json()['starts_at'])
        self.assertFalse(waiting_state['can_start'])
        RaceSession.objects.filter(code=code).update(started_at=timezone.now() - timedelta(seconds=1))
        self.assertTrue(joiner.get(f'/race/{code}/state/').json()['started'])
        self.assertEqual(joiner.post(f'/race/{code}/join/', {'name': 'Late guest'}).status_code, 409)

    def test_only_host_can_change_quote_before_race_and_quote_syncs(self):
        code = self.create_room().json()['code']
        original_quote = RaceSession.objects.get(code=code).quote
        joiner = self.client_class()
        joiner.post(f'/race/{code}/join/', {'name': 'Guest Two'})

        denied = joiner.post(f'/race/{code}/quote/')
        self.assertEqual(denied.status_code, 403)

        with patch('core.views.fetch_random_quote', return_value=('A fresh room quote from the API.', 'Writer')):
            changed = self.client.post(f'/race/{code}/quote/')
        self.assertEqual(changed.status_code, 200)
        self.assertNotEqual(changed.json()['quote'], original_quote)
        self.assertEqual(joiner.get(f'/race/{code}/state/').json()['quote'], changed.json()['quote'])

        self.client.post(f'/race/{code}/start/')
        locked = self.client.post(f'/race/{code}/quote/')
        self.assertEqual(locked.status_code, 409)

    def test_signup_logs_user_in_and_user_is_attached_to_race(self):
        response = self.client.post('/account/signup/', {
            'username': 'runner', 'password1': 'Strong-test-pass-2026', 'password2': 'Strong-test-pass-2026',
        })
        self.assertEqual(response.status_code, 302)
        self.assertTrue(User.objects.filter(username='runner').exists())
        room = self.client.post('/race/create/', {'quote': 'Account quote'})
        self.assertEqual(room.status_code, 200)
        participant = RaceParticipant.objects.get(race__code=room.json()['code'])
        self.assertEqual(participant.user.username, 'runner')

    def test_random_quote_has_fallback_shape(self):
        with patch('core.views.fetch_random_quote', return_value=('A longer quote from the API.', 'A. Writer')):
            response = self.client.get('/quote/')
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json(), {'quote': 'A longer quote from the API.', 'author': 'A. Writer'})

    def test_quote_api_failure_uses_long_fallback(self):
        with patch('core.views.httpx.get', side_effect=httpx.ConnectError('offline')):
            response = self.client.get('/quote/')
        self.assertEqual(response.status_code, 200)
        self.assertGreater(len(response.json()['quote']), 100)


class ScoreAndLeaderboardTests(TestCase):
    def start_room(self, client, quote, seconds_ago):
        code = client.post('/race/create/', {'name': 'Racer', 'quote': quote}).json()['code']
        client.post(f'/race/{code}/start/')
        RaceSession.objects.filter(code=code).update(started_at=timezone.now() - timedelta(seconds=seconds_ago))
        return code

    def sign_up(self, client, username):
        client.post('/account/signup/', {'username': username, 'password1': 'Strong-test-pass-2026',
                                         'password2': 'Strong-test-pass-2026'})

    def test_impossible_progress_is_capped(self):
        code = self.start_room(self.client, 'word ' * 120, seconds_ago=1)
        response = self.client.post(f'/race/{code}/progress/', {'progress': 100, 'wpm': 200, 'accuracy': 100})
        self.assertEqual(response.status_code, 200)
        participant = RaceParticipant.objects.get(race__code=code)
        self.assertLess(participant.progress, 10)
        self.assertIsNone(participant.finished_at)

    def test_signed_in_finish_saves_server_measured_result(self):
        self.sign_up(self.client, 'runner')
        quote = 'Account quote for the leaderboard test.'
        code = self.start_room(self.client, quote, seconds_ago=10)
        response = self.client.post(f'/race/{code}/progress/', {'progress': 100, 'wpm': 999, 'accuracy': 97})
        self.assertTrue(response.json()['saved'])
        result = TypingResult.objects.get(user__username='runner')
        self.assertAlmostEqual(result.wpm, round(len(quote) / 5 / (10 / 60)), delta=2)
        self.assertEqual(result.accuracy, 97)
        # Finishing twice does not save a second result.
        self.client.post(f'/race/{code}/progress/', {'progress': 100, 'wpm': 50, 'accuracy': 97})
        self.assertEqual(TypingResult.objects.count(), 1)

        board = self.client.get('/leaderboard/').json()
        self.assertEqual(board['week'][0]['name'], 'runner')
        self.assertEqual(board['all'][0]['wpm'], result.wpm)
        stats = self.client.get('/me/stats/').json()
        self.assertTrue(stats['signed_in'])
        self.assertEqual((stats['best'], stats['races'], len(stats['recent'])), (result.wpm, 1, 1))

    def test_guest_results_are_not_saved_and_low_accuracy_is_not_ranked(self):
        code = self.start_room(self.client, 'Guest quote', seconds_ago=5)
        self.client.post(f'/race/{code}/progress/', {'progress': 100, 'wpm': 40, 'accuracy': 99})
        self.assertEqual(TypingResult.objects.count(), 0)
        self.assertEqual(self.client.get('/me/stats/').json(), {'signed_in': False})

        member = self.client_class()
        self.sign_up(member, 'sloppy')
        code = self.start_room(member, 'Sloppy quote', seconds_ago=5)
        member.post(f'/race/{code}/progress/', {'progress': 100, 'wpm': 40, 'accuracy': 50})
        self.assertEqual(TypingResult.objects.count(), 1)
        self.assertEqual(self.client.get('/leaderboard/').json()['all'], [])

    def test_post_without_csrf_token_is_rejected(self):
        strict = self.client_class(enforce_csrf_checks=True)
        self.assertEqual(strict.post('/race/create/', {'name': 'Nope'}).status_code, 403)

    def test_cleanup_command_removes_old_rooms_but_keeps_results(self):
        self.sign_up(self.client, 'keeper')
        code = self.start_room(self.client, 'Keep my result', seconds_ago=5)
        self.client.post(f'/race/{code}/progress/', {'progress': 100, 'wpm': 40, 'accuracy': 99})
        fresh = self.client.post('/race/create/', {'quote': 'Fresh room'}).json()['code']
        RaceSession.objects.filter(code=code).update(created_at=timezone.now() - timedelta(hours=30))
        out = StringIO()
        call_command('cleanup_rooms', stdout=out)
        self.assertIn('Deleted 1 room', out.getvalue())
        self.assertFalse(RaceSession.objects.filter(code=code).exists())
        self.assertTrue(RaceSession.objects.filter(code=fresh).exists())
        self.assertEqual(TypingResult.objects.filter(user__username='keeper').count(), 1)

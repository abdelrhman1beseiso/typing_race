# Touch Typing Test — Django Web Port

A web port of the Textual terminal typing-test app, built with Django + vanilla JS.

## Setup

```bash
# 1. Create & activate a virtual environment
python -m venv venv
source venv/bin/activate          # Windows: venv\Scripts\activate

# 2. Install dependencies
pip install -r requirements.txt

# 3. Run the dev server
python manage.py runserver
```

Apply the database schema once with `python manage.py migrate`, then open **http://127.0.0.1:8000** in your browser.

## Race rooms

Before starting, choose a guest identity or signed-in account, then choose a solo race or a friend room. A room creator is its host. Participants can join while the room is waiting; only the host can start the race. Once started, participants see live progress bars, WPM, and accuracy. The quote is randomly selected from a bundled collection, so races do not depend on an external quote API. New accounts can be created from the page; existing accounts can use **Sign in**.

The app uses database-backed race rooms and browser sessions. SQLite is suitable for local development and light use. For a busy public deployment, configure PostgreSQL through Django's `DATABASES` setting and run multiple Django workers behind an application server; the race API uses HTTP polling, so no WebSocket server is needed.

Run the checks with `python manage.py check` and the workflow tests with `python manage.py test core`.

## Accounts, results and leaderboard

Signed-in racers have every finished race saved (`TypingResult`). The server measures the official
speed itself (whole quote over the time since "go") and caps progress at what a human could have typed,
so stats sent from a browser can't be faked. `/leaderboard/` lists each account's best speed for the last
7 days and all time (races under 85% accuracy don't count); `/me/stats/` feeds the "Your progress" chart.

## Deploying on PythonAnywhere

```bash
git pull
python manage.py migrate          # needed once for the results table
python manage.py test core
touch /var/www/<username>_pythonanywhere_com_wsgi.py   # reload the site
```

- `DEBUG` is off automatically on PythonAnywhere (set `DJANGO_DEBUG=1` to force it on).
- The secret key comes from `DJANGO_SECRET_KEY`, or is generated once into `.secret_key` (git-ignored).
- Turn on **Force HTTPS** in the Web tab.
- Add a daily scheduled task to delete old rooms (saved results are kept):
  `cd ~/<project folder> && python manage.py cleanup_rooms`

## Type Faster (typing lessons)

The **Type faster** button opens a 14-lesson course: home row, top row, bottom row, everyday words,
capitals, punctuation, numbers, then whole sentences. Each lesson shows an on-screen keyboard that lights
the next key and names the finger to use, and ends with a coach note. Reach the goal speed at 95% accuracy
to pass; 97% / 99% accuracy at higher speeds earns 2 and 3 stars. Every race and lesson also records which
keys you miss, and **Practice weak keys** builds a drill from them.

Lesson progress and key statistics are stored in the browser (`localStorage`: `typing.lessons`,
`typing.keys`), so no database change is needed. Lessons never affect leaderboards or personal bests.

### Finger guide and sound

Starting a lesson first shows an animated pair of hands settling onto the home row: each finger lands on
its key (A S D F, J K L ;) with a tick that rises in pitch, then both thumbs rest by Space. Press
**Enter** or **Start typing** to begin, **Watch again** to replay, or use **Finger guide** inside a lesson.
Untick "Show before every lesson" to skip it. While typing a lesson there is a soft tick per key and a low
thud for a mistake; **Sound on/off** is remembered in the browser (`typing.sound`). The sounds are
synthesized with the Web Audio API, so no audio files are needed.

## Keybindings (same as the original Textual app)

| Key | Action |
|-----|--------|
| `G` | Generate a new quote before joining a race |
| `R` | Retry the current quote (when not typing) |
| any key | Jump back into the quote during a live race |
| `D` | Toggle dark / light theme (remembered per browser) |
| `Esc` | Reset (while typing) |

## Scoring

- **WPM** counts correctly typed characters (5 characters = 1 word) from the moment the race goes live.
- **Accuracy** is based on every keystroke, so corrected typos still count as mistakes.
- A race only finishes once the quote is typed exactly; progress counts the correct part of the text.
- Pasting into the typing field is disabled. Personal bests (accuracy ≥ 85%) are saved in the browser.

## Project structure

```
typing_test_django/
├── manage.py
├── requirements.txt
├── typing_test_django/       # Django project package
│   ├── settings.py
│   ├── urls.py
│   └── wsgi.py
└── core/                     # Main app
    ├── views.py              # Account, quote, and race endpoints
    ├── models.py             # Isolated race rooms and participants
    ├── migrations/           # Database schema
    ├── tests.py              # Race flow and account tests
    ├── urls.py
    └── templates/
        └── core/
            └── index.html    # All UI + JS logic lives here
```

## How it maps to the original app

| Textual | Django / Web |
|---------|-------------|
| `TypingTest.compose()` | `index()` view renders `index.html` |
| `action_regenerate()` | `/quote/` endpoint (calls httpx internally) |
| `handle_input_changed()` | `input` event listener in JS |
| `update_wpm()` | `updateWpm()` in JS |
| `action_reset()` | `actionReset()` in JS |
| `StatusBar` reactive | DOM updates via `setStatus()` / `setWpm()` |
| `Input.error` CSS class | `#input-field.error` CSS class |
| `BINDINGS` | `keydown` listener |
| `Header(show_clock=True)` | `tickClock()` updating `#clock` |

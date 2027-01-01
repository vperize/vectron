# Skills for Vector

A skill is one file, `vector_<name>.py`, next to `vector_claude_bridge.py` in `src`. It is switched on by
name: `setup_vector_bridge.ps1 -Skills work,sight,cube`. No other file needs a change. The
examples are `vector_work.py`, `vector_sight.py`, `vector_cube.py`, `vector_research.py` and `vector_briefing.py`.

Python 3.10 or later. What is installed: the standard library, and what is in `requirements.txt` and
`requirements-voice.txt` at the top of the repository. It runs on Windows with no console window, so give every
subprocess `CREATE_NO_WINDOW`.

## What the file holds

| Name | What it is |
| --- | --- |
| `TOOLS` | List of MCP tool definitions. Few and short, because they go with every question to haiku |
| `prompt()` | One to three sentences that are added to every question |
| `run(name, arguments)` | Runs a tool. Returns text, or a list of MCP content blocks (text, image). Raise an exception worded for Vector if it can't be done, without quoting the person, because Claude Code writes that in a log. Return within about 5 s, or start a thread |
| `start(vector)` | Called once when the connector starts. Keep `vector`, described below |
| `SLOW` | Tools that take a few seconds. He says that he is checking first |
| `FROM_OUTSIDE` | Tools that return text others may have written (web, photos, issues). After one, nothing in `STARTS`, `KEEPS` or `CHANGES` works in that question, nor can he change his memory or his bedtime. His own `look` and WirePod's photo count too. Return `vector_skills.Own("...")` when nothing in the text comes from outside this time |
| `STARTS` | Tools that start or save something. Refused after outside text, and when what the person said sounds private. One action of a tool is written as `"patrol:start"` |
| `CHANGES` | Tools that end or delete something. Refused after outside text, but not when it sounds private |
| `KEEPS` | Tools that save something. The same rules as `STARTS` |
| `MOVES` | Tools that need his body or camera. They are called as `run(name, arguments, body)`, and only offered in "Hey Vector, <whole request>" questions |
| `ORDERS` | Whole sentences that are carried out without Claude choosing a tool: `{"status report": (r"status report", work)}`. `work()` returns what he says, and may take a while: he says that he is looking. It counts as text from outside |
| `running()` | True while something runs that an update must not cut off |
| `stand_down()` | Called when they say "stand down". End what makes him move, watch or count, without a word |
| `forget()` | Called when something private came up, or they asked him to forget it. Drop what you still hold |

All but `TOOLS`, `prompt`, `run` and `start` may be left out.

## `body`: moving and photos

    body.run("drive", {"distance_cm": 40})          tools: drive, turn, look, move_head, move_lift,
    body.run("look", {"direction": "up"})           go_to_charger, status
    body.murmur("Still looking.")                   says something short while he is busy

`run` returns content blocks. For `look`, the second one is a JPEG in high resolution
(`base64.b64decode(blocks[1]["data"])`). A photo reaches Claude only if your tool returns it.
A move that stops early says why in its text ("Stopped after 12 cm: ..."). When he has been let
go, `run` raises `vector_body.BodyError`: then stop, don't try to get him back.

A tool in `MOVES` makes him say a word about it first. Don't put it in `SLOW` too. Take the photos
before the tool returns, because he can't move any more once he speaks. The limits for one
question are 60 s, 15 actions and 3 m. If he is lifted in the middle of a move, no other move follows. `body.asked` is what the person said.

## `vector`: outside a question

| Call | What it does |
| --- | --- |
| `vector.say(text)` | He says it in his own voice once nobody has needed him for 20 s. At night it waits until morning. Two short sentences at most. `wait=True` returns True once he has said it. `within=60`: not worth saying after so many seconds. A touch cuts it short, and "stand down" drops what is still waiting. If they call him in the middle, he starts on it again later, `tries` times in all (3). `kind="event"`, `"analysis"` or `"asked"` (an answer to something they just did) is also said in deep focus, everything else waits until that is over |
| `vector.tell(text, gesture)` | Like `say` with `wait=True`, but with a gesture if he may be moved: `"alert"`, `"proclaim"` or `"droop"`, see `vector_body.py`. None of them turns his wheels. Returns `"dismissed"` if a touch cut it short. Call it in a thread, because it waits for a good moment. `text` can also be a function that returns the words, for news that changes meanwhile |
| `vector.touched(seconds)` | Watches him for so long. True as soon as someone strokes or lifts him |
| `vector.events()` | Today's calendar as `[(when, what, whether it takes all day)]`. Before he says a title, pass it through `vector_extras.presentable(title)`. `vector.events` is None if there is no calendar |
| `vector.setting(name)` | What `bridge_config.json` says, or an empty text |
| `vector.free(seconds)` | False while he is answering, was asked something so recently, or should be asleep |
| `vector.night()` | True in his sleeping hours, when he says nothing unasked |
| `with vector.body(seconds=60, cm=300, actions=15) as body:` | Takes hold of him, up to 180 s, 1000 cm and 60 actions. Raises `BodyError` if he isn't free, if another skill has him or if his battery is low. He is let go the moment someone says "Hey Vector" or asks something, also in the middle of a move |
| `vector.stay_out()` | Call it when they send him off somewhere. It cancels the drive back to his charger that `-Return on` may still have waiting |
| `vector.status()` | on_charger, charging, held, touched, asleep |
| `vector.ask(model, system, text, tools="", timeout=60, photos=())` | One question to Claude, on the account that was chosen, with no tools unless you name them (`"WebSearch"`). `photos` are JPEG bytes |
| `vector.listen(names, callback)` | Calls `callback(fields)` for his events, such as `["object_event"]`. Reconnects by itself. Field numbers are those of the Event message |
| `vector.connect()` | (channel, sign-in details) for any other call. Close it afterwards |
| `vector.log(text)` | A line in bridge.log. Never what someone said, wrote or showed him |

## Threads and locks

Each question, skill and connection has threads of its own. Take locks in this order, and never the other way round:

1. your skill's own lock
2. `Access`, which one skill at a time holds while it has him
3. `Turn.lock`, around one call to him

Nothing that lets go of him may wait for a lock. `Turn.close()` therefore sets `closed` and `release` first, and a move
looks at `closed`, `lifted` and his sensors every 20 ms. Don't hold your own lock while he speaks or moves.

## Rules

- His own behaviour, roaming included, must not be hampered. While `vector.body()` has him he does
  nothing of his own. So use it only for something they asked for, and briefly. Listening, saying
  something and taking a photo need no hold of him.
- Nothing wakes him in his sleeping hours, if he has any.
- Treat what may be about a patient, a password or anything else private as something that isn't
  kept, logged or sent on. `vector_learn.private(text)` and `vector_learn.paused()` help, but they go
  by patterns and miss things. Photos can show screens, letters and people: keep them in memory, and
  save one only if they asked for that.
- The person's Documents folder may sync to a cloud service, so say so if you write there.
- Never use control level 10: it switches off his edge reflex. Never send pictures to his face:
  that reportedly crashes a Vector 2.0.
- Never take him off his charger unless someone just asked him to move. It may stand on a table, and
  nothing takes him back: he wanders about until he falls or his battery is low. Only after a question does he
  drive back by himself, and only with `-Return on`.
- Settings and data go next to the connector, as `<name>.json` or a folder `<name>`. Add them to
  what `-Remove` deletes in `setup_vector_bridge.ps1`.
- WirePod catches many phrases before Claude hears them, see `wirepod_phrases.py`. Anything with
  "stop" or "cancel the" is lost. Test the phrases you teach.
- Keep the tools few. With everything switched on there are already 28, and the more there are, the more often a
  small model says that something is saved without saving it.

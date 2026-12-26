"""Let more of what people say to Vector reach Claude.

WirePod runs a built-in command if one of its phrases appears anywhere in what was
said. So "turn left and tell me what you see" only turns left, "what's a good film" is
taken as praise, and anything with "game", "home", "first" or "might" in it never gets
to Claude. This makes most commands need the whole phrase. "Turn left" on its own still
works as before.

Weather goes to Claude completely: WirePod needs a paid or registered weather account,
and without one it always answers 120 degrees. Turn on the connector's extras for that.

  python wirepod_phrases.py "<WirePod folder>/chipper/intent-data/en-US.json"
  add --undo to put the original file back

Restart WirePod afterwards. Updating WirePod replaces the file, so run this again then. It
notices the new file and keeps that as the original.
"""
import json
import os
import shutil
import sys

# Command -> whole phrases to accept as well as WirePod's own.
WHOLE_PHRASE_ONLY = {
    "intent_imperative_forward": ["go forward", "drive forward", "go forwards", "come forward"],
    "intent_imperative_backup": ["go back", "go backwards", "back away", "move back", "reverse"],
    "intent_imperative_turnleft": ["turn left", "turn to the left"],
    "intent_imperative_turnright": ["turn right", "turn to the right"],
    "intent_imperative_turnaround": ["turn round", "spin around"],
    "intent_imperative_lookatme": ["look at me", "stare at me"],
    "intent_imperative_come": ["come over here"],
    "intent_imperative_praise": ["good boy", "well done", "good job", "you're awesome", "you're amazing"],
    "intent_imperative_abuse": ["bad vector", "i hate you"],
    "intent_imperative_affirmative": [],
    "intent_imperative_apologize": ["i'm sorry"],
    "intent_imperative_love": ["i love you vector"],
    "intent_imperative_dance": ["do a dance", "let's dance"],
    "intent_imperative_fetchcube": ["fetch your cube", "get your cube", "go get your cube", "bring me the cube"],
    "intent_imperative_findcube": ["where's your cube", "where is your cube", "find the cube"],
    "intent_explore_start": ["explore", "go explore", "go exploring"],
    "intent_system_charger": ["go home", "go to your charger", "go charge", "find your charger",
                              "go back to your charger", "go to your home"],
    "intent_system_sleep": ["take a nap", "time to sleep", "go to bed"],
    "intent_greeting_hello": ["hello vector", "hi", "hi vector"],
    "intent_greeting_goodmorning": ["good morning vector", "good afternoon", "good evening"],
    "intent_greeting_goodnight": ["good night", "good night vector"],
    "intent_greeting_goodbye": ["bye", "bye bye", "goodbye vector", "see you later"],
    "intent_seasonal_happynewyear": ["happy new year"],
    "intent_seasonal_happyholidays": ["happy holidays", "merry christmas", "happy christmas"],
    "intent_character_age": ["how old are you"],
    "intent_names_ask": ["what's my name", "what is my name", "do you know my name"],
    "intent_clock_time": ["what's the time", "what is the time", "tell me the time"],
    "intent_knowledge_promptquestion": ["i've got a question", "let's have a conversation"],
    "intent_photo_take_extend": ["take a photo", "take a picture", "take a picture of me", "take a selfie",
                                 "take a photo of us", "take a picture of us"],
    "intent_play_rollcube": ["roll the cube"],
    "intent_play_popawheelie": ["do a wheelie", "pop a wheelie"],
    "intent_play_fistbump": ["fist bump", "give me a fist bump", "bump fists"],
    "intent_play_blackjack": ["let's play blackjack", "play cards"],
    "intent_play_pickupcube": ["pick up your cube", "pick up the cube"],
    "intent_play_keepaway": ["play keep away"],
    "intent_play_anytrick": ["show me a trick", "do something cool"],
    "intent_blackjack_hit": ["hit me"],
    "intent_blackjack_stand": [],
    "intent_amazon_signin": [],
    "intent_weather_extend": None,  # None: never, always ask Claude
}
# These need other words around them, such as the number of minutes, so they keep
# matching anywhere, but only on words that can't mean much else.
CLEARER_WORDS = {
    "intent_clock_settimer_extend": ["timer"],
    "intent_imperative_eyecolor": ["eye color", "eye colour", "eyes to"],
    "intent_imperative_volumelevel_extend": ["volume"],
    "intent_names_username_extend": ["my name is"],
    "intent_message_recordmessage_extend": ["record a message"],
}


def ours(path):
    """True if this script wrote the file: WirePod's own always has words for the weather."""
    try:
        with open(path, encoding="utf-8") as source:
            return any(intent["name"] == "intent_weather_extend" and not intent["keyphrases"] for intent in json.load(source))
    except (ValueError, KeyError, TypeError, FileNotFoundError):  # cut off while it was written
        if os.path.exists(path + ".original"):
            return True
        sys.exit(f"{path} is missing or damaged. Install WirePod again to get its own phrases back.")


def main(path, undo=False):
    backup = path + ".original"
    if not ours(path):
        if undo:
            return "These are WirePod's own phrases already. Nothing was changed."
        if os.path.exists(backup):  # from before WirePod was updated
            os.replace(backup, backup + ".old")
    elif not os.path.exists(backup):
        sys.exit(f"{backup} is missing, so there is nothing to start from. Install WirePod again to get its own phrases back.")
    if undo:
        os.replace(backup, path)
        return "Put WirePod's original phrases back. Restart WirePod."
    # Start from the original each time, so running this twice changes nothing more.
    with open(backup if os.path.exists(backup) else path, encoding="utf-8") as source:
        intents = json.load(source)
    missing = (WHOLE_PHRASE_ONLY.keys() | CLEARER_WORDS) - {intent["name"] for intent in intents}
    if missing:
        sys.exit(f"This WirePod version has no {', '.join(sorted(missing))}. Nothing was changed.")
    for intent in intents:
        name = intent["name"]
        if name in CLEARER_WORDS:
            intent["keyphrases"] = CLEARER_WORDS[name]
        elif name in WHOLE_PHRASE_ONLY:
            extra = WHOLE_PHRASE_ONLY[name]
            intent["requiresexact"] = True
            # Speech-to-text may or may not write the apostrophe in "what's".
            wanted = [] if extra is None else intent["keyphrases"] + extra + [p.replace("'", "") for p in extra]
            intent["keyphrases"] = list(dict.fromkeys(wanted))
    if not os.path.exists(backup):
        shutil.copyfile(path, backup + ".new")
        os.replace(backup + ".new", backup)
    with open(path + ".new", "w", encoding="utf-8") as out:
        json.dump(intents, out, indent=2, ensure_ascii=False)
    os.replace(path + ".new", path)
    return f"Done. The original is in {backup}. Restart WirePod."


if __name__ == "__main__":
    args = [arg for arg in sys.argv[1:] if arg != "--undo"]
    if len(args) != 1:
        sys.exit(__doc__)
    print(main(args[0], "--undo" in sys.argv))

"""Concept library: how a proven original-creator format becomes a specific Jay Society video.

Each archetype belongs to one category and is matched to original-creator breakouts by what those videos are
(vidIQ's description and format). An idea is only produced when real original-creator videos match it; the library
supplies the execution (what to record, how, why it entertains, why viewers come back), never the evidence.
Variants rotate by date so the same format does not read identically every day. All text is guidance written for
Jay Society (AI-suggested), and is labelled that way in the app.
"""
from __future__ import annotations

import hashlib

A = dict  # readability


LIBRARY: dict[str, list[dict]] = {
    "rizz": [
        A(key="dating_storytime", match=["story", "storytelling", "anecdote", "tells a", "shares an awkward", "car chat",
                                         "misunderstanding", "interaction where"],
          variants=[
              A(title="Storytime: the 'compliment' that ended the talking stage",
                record="One real story, told straight to camera, about a line you thought was smooth that went wrong "
                       "(dating app, DMs or in person).",
                hook="\"I really thought this was rizz...\" (then a 1-second pause and your face)",
                steps=["Open on the exact line you said, word for word, as on-screen text.",
                       "Tell the setup in under 10 seconds: who, where, what you were going for.",
                       "Show the reply as a screenshot (name and photo blurred) or read it out in their tone.",
                       "Land your honest reaction, then end on a question: \"be honest, was I wrong?\""],
                beats=["Example shape (use your real story): you opened with \"you look like you'd steal my hoodie\", "
                       "she replied \"I would never wear something that ugly\", you replied \"so that's a yes?\".",
                       "Cut to your face for one full second after the reply: the silence is the joke."],
                caption="be honest… was I wrong? 😭",
                keywords=["dating storytime", "rizz fail", "talking stage"],
                tags=["datingstorytime", "rizzfail", "storytime", "dating"]),
              A(title="Rate my worst rizz attempts, 1 to 10",
                record="Three of your own real failed lines, each told in one breath with a rating card on screen.",
                hook="\"I'm rating my own worst rizz, and number three is a crime.\"",
                steps=["One line per beat: say it, show the reaction you got, put your score on screen.",
                       "Rank from bad to worst; save the worst for last.",
                       "Ask viewers to rate the last one in the comments."],
                beats=["Three real lines from your DMs or apps, from 'mid' to 'crime'.",
                       "Score card on screen for each (7/10, 3/10, -2/10); the last score goes negative."],
                caption="rate number 3 honestly 💀",
                keywords=["rizz fail", "worst pickup lines", "rate my rizz"],
                tags=["rizz", "rizzfail", "pickuplines", "dating"]),
          ],
          entertainment="Self-roasting a real, specific moment: the viewer gets the cringe and the payoff in under 40 seconds.",
          why_audience="Dating humor is one of the ideal viewer's core interests, and the joke is about you, not someone "
                       "else's clip.",
          why_return="Every viewer has a story to compare: comments turn into new story requests (\"part 2\").",
          duration_s=40, sound="Original audio (your voice); no music under the punchline."),
        A(key="dating_take", match=["perspective", "observation", "monologue", "jokes about", "icks", "listicle",
                                    "turn-offs", "cynical", "dating dynamic", "preference"],
          variants=[
              A(title="My dating icks, ranked (a 20-something guy's version)",
                record="A talking-head list of 4-5 specific dating icks from your own life, ranked to number one.",
                hook="\"Number one on this list ends it instantly, no second date.\"",
                steps=["Number each ick on screen; one sentence each, with a quick face or demonstration.",
                       "Keep it specific (what they did, where) and playful, never about looks.",
                       "Save the most relatable one for number one and ask \"which one is yours?\""],
                beats=["Starter list to replace with your own: replies \"lol\" to a paragraph; films the waiter for TikTok; "
                       "says \"I'm not like other girls\" then is exactly like other girls; claps when the plane lands; "
                       "asks for your location on the first day.",
                       "Act out each one in two seconds (the face you make, the phone you put down)."],
                caption="number 1 is non-negotiable 😭",
                keywords=["dating icks", "dating red flags", "ick list"],
                tags=["icks", "theick", "dating", "redflags"]),
              A(title="Hot take: the talking stage should have a time limit",
                record="One confident opinion about modern dating, defended in three quick points, straight to camera.",
                hook="\"If you've been 'talking' for three months, I have bad news.\"",
                steps=["State the take as on-screen text in frame one.",
                       "Three reasons, each with a short example from your own life.",
                       "End by inviting disagreement: \"tell me I'm wrong.\""],
                beats=["Reason 1: after three months it's a relationship without the title (your example).",
                       "Reason 2: the 'what are we' talk only gets harder (your example).",
                       "Reason 3: your own record for the longest talking stage, and how it ended."],
                caption="tell me I'm wrong 🤷🏾‍♂️",
                keywords=["talking stage", "dating hot take", "modern dating"],
                tags=["talkingstage", "datingadvice", "hottake", "dating"]),
          ],
          entertainment="A clear, slightly provocative opinion delivered with personality; the comments argue for you.",
          why_audience="Dating humor and opinions from someone their age; it sells your voice and point of view.",
          why_return="Opinions build a 'what does he think about X' habit; every debate in the comments is a follow-up video.",
          duration_s=35, sound="Original audio (your voice)."),
        A(key="dating_skit", match=["skit", "both sides", "self-dialogue", "pov", "acting", "reaction-to-skit"],
          variants=[
              A(title="Skit: me texting vs. me on the actual date",
                record="A two-part skit playing both versions of yourself: confident over text, nervous in person.",
                hook="On-screen text: \"me over text\" (smooth line), then a hard cut to \"me on the date\".",
                steps=["Change one thing per character (hoodie on/off, glasses) so the switch reads instantly.",
                       "Three exchanges max; the last one is the biggest gap between the two versions.",
                       "Shoot both sides at eye level, same spot, one take per line."],
                beats=["Text: \"you up? 😏\" / Date: \"so... um... do you like... food?\"",
                       "Text: a perfectly timed meme in 4 seconds / Date: the waiter says \"enjoy your meal\" and you say "
                       "\"you too\".",
                       "Text: \"I'll pick the spot 😌\" / Date: standing outside, \"wait which one was it again\"."],
                differs="Proof creators played both sides of someone else's conversation; your version plays two "
                        "versions of yourself, so the joke is self-roast, not a copy.",
                caption="the confidence was only in the texts 😭",
                keywords=["texting vs in person", "dating skit", "first date nerves"],
                tags=["datingskit", "firstdate", "skit", "dating"]),
          ],
          entertainment="Playing two versions of yourself is pure personality, and the contrast is the joke.",
          why_audience="Relatable dating humor for 18-29 viewers, carried entirely by you.",
          why_return="A recurring pair of characters can come back with new situations every week.",
          duration_s=30, sound="Original audio; a short trending sound only on the cut, if it fits."),
        A(key="dating_wrapped", match=["wrapped", "presentation", "statistics", "data presentation"],
          variants=[
              A(title="My 2026 Dating Wrapped",
                record="A Spotify-Wrapped-style recap of your dating year: 'top' categories with funny real numbers.",
                hook="Hold up a 'Dating Wrapped 2026' slide: \"this was not my year.\"",
                steps=["Make 4-5 slides on your phone or laptop (most-used opener, longest talking stage, ghosted count, "
                       "money spent on dates).",
                       "React to each slide like you're seeing it for the first time.",
                       "End on 'top genre: situationships' or your own punchline."],
                beats=["Slides: 'Top opener: \"wyd\" (used 212 times)', 'Longest talking stage: 4 months, 0 dates', "
                       "'Most ghosted month: October', 'Top genre: situationships'. Use your real numbers."],
                caption="2026 was a learning experience 💀",
                keywords=["dating wrapped", "wrapped 2026", "dating year recap"],
                tags=["datingwrapped", "wrapped", "dating"]),
          ],
          entertainment="A timely December format (Wrapped season) turned into self-roast comedy.",
          why_audience="Rides a moment the whole audience is talking about this month, with dating humor on top.",
          why_return="Viewers send their own 'wrapped'; it works again for friends, streams or games.",
          duration_s=45, sound="Original audio; optional quiet beat under the slides.", season_months=[11, 12, 1]),
    ],
    "reactions": [
        A(key="transformative_commentary", match=["critique", "critiques", "commentary", "comedic reactions",
                                                  "reacts to and", "skit video", "live commentary"],
          variants=[
              A(title="Rate and roast: a viral skit, graded like a teacher",
                title_t="Rate and roast: {subject} ({views} views), graded like a teacher",
                target_kinds=["interview", "skit", "streamer_moment", "viral_moment"],
                record="Split screen: a short viral comedy skit on top, you below; pause three times to grade it.",
                record_t="Split screen: @{handle}'s {what} on top ({url}), you below; pause three times to grade it.",
                hook="\"This skit has 4 million views. Let's see if it deserves it.\"",
                hook_t="\"This {what} has {views} views. Let's see if it deserves it.\"",
                steps=["Use only short excerpts; pause at each beat and add your own joke or verdict (that is the content).",
                       "Show a running grade on screen (A to F) that changes with each pause.",
                       "End with the final grade and one line on what you'd change."],
                caption="the final grade is fair 😭",
                keywords=["skit reaction", "reacting to skits", "rating skits"],
                tags=["reaction", "skit", "reacting"]),
              A(title="First listen: grading this week's most-talked-about rap verse",
                title_t="First listen: grading {subject} ({views} views)",
                target_kinds=["music"],
                record_t="Your first, honest listen to @{handle}'s verse ({url}), rated bar by bar.",
                record="Your first, honest listen to a new hip-hop/R&B verse everyone is talking about, rated bar by bar.",
                hook="Your face on the first bar, unedited, then: \"okay wait...\"",
                steps=["Pick the verse from this week's trend signals (below); keep excerpts short.",
                       "Pause on the best and worst bar and explain why in one sentence each.",
                       "Give a score out of 10 and ask who should hop on next."],
                caption="the second half changed my score 😭",
                keywords=["first reaction", "rap reaction", "verse reaction"],
                tags=["reaction", "rapreaction", "firstlisten", "hiphop"]),
          ],
          needs_target=True,
          entertainment="Your opinion is the product: the clip is only the prompt, your pauses and verdicts are the joke.",
          why_audience="Reactions to hip-hop and viral moments are exactly what the ideal viewer watches streamers do.",
          why_return="A running rating series ('grading every viral skit this week') gives viewers a reason to follow.",
          duration_s=45, sound="Source audio ducked under your voice; never post the source audio alone."),
    ],
    "gta": [
        A(key="rp_self_react", match=["of herself", "of himself", "his own", "her own", "own gameplay", "roleplay"],
          variants=[
              A(title="Reacting to my own worst GTA RP moment",
                record="A clip from your own GTA RP session where your character messed up, with you reacting on camera "
                       "in split screen.",
                hook="On-screen text: \"my character was having a bad day...\" then the moment hits.",
                steps=["Record RP sessions with OBS (gameplay + face cam + voice chat) so moments are already captured.",
                       "Pick the 15-30 seconds where your character fails or says something unhinged.",
                       "Split screen: you on top reacting now, gameplay below; add one line of context as text."],
                beats=["Best kind of moment: your character confidently explains a plan, then fails it within 5 seconds.",
                       "Freeze-frame right before the fail, cut to your face now, then let it play."],
                caption="my character needs therapy 😭",
                keywords=["gta rp funny moments", "gta rp", "fivem"],
                tags=["gtarp", "gta", "fivem", "gta6"]),
          ],
          entertainment="You are both the character and the audience: the double reaction is the personality hook.",
          why_audience="Gaming entertainment led by your voice, not by footage of a famous streamer.",
          why_return="A recurring RP character becomes a series viewers follow.",
          duration_s=45, sound="Game audio + your voice; no music over the dialogue."),
    ],
    "videochat": [
        A(key="monkey_bit", match=["video chat", "omegle", "monkey", "strangers", "random chat"],
          variants=[
              A(title="Same opener, 10 strangers on Monkey: who laughs first?",
                record="One prepared line or bit, tried on 10 random video chats, cut to the best 4-5 reactions.",
                hook="Your line, then the first stranger's face. No intro.",
                steps=["Screen-record the chat with your face cam and both audio sources.",
                       "Keep only the strongest reactions, ending on the best one.",
                       "Blur or skip anyone who looks under 18; never show personal info."],
                beats=["Example opener: \"quick question, do I look like I'd be good at Mario Kart?\" (your own line works better).",
                       "Rank the 4-5 kept reactions from polite to unhinged; the last one carries the video."],
                caption="the last one had me crying 😭",
                keywords=["monkey app", "omegle funny", "video chat strangers"],
                tags=["monkeyapp", "omegle", "strangers"]),
          ],
          entertainment="Unscripted reactions from strangers; your timing carries the bit.",
          why_audience="Streamer-culture comedy built on your interactions with people.",
          why_return="A new bit each week ('same opener, 10 strangers') is a repeatable series.",
          duration_s=45, sound="Original audio."),
    ],
    "interviews": [
        A(key="same_question", match=["interview", "asking", "asks", "questions", "street", "hot seat"],
          variants=[
              A(title="One spicy dating question, asked to 10 people",
                record="The same playful dating question asked to 10 people (friends, campus, or a stream collab).",
                hook="The question on screen, then the funniest answer first.",
                steps=["One question only; ask it the same way every time.",
                       "Close mic on the person speaking; get consent on camera.",
                       "Order answers from good to wildest."],
                beats=["Example questions: \"what's the most toxic thing you've done in a talking stage?\", \"split the bill on a "
                       "first date: yes or no?\", \"what's an instant 'no' on a dating profile?\" (pick one).",
                       "Your face between answers is the edit: one-second reaction cut after each."],
                caption="the last answer 😭",
                keywords=["street interview", "asking strangers", "dating questions"],
                tags=["streetinterview", "interview", "datingquestions"]),
          ],
          entertainment="Unexpected answers plus your reactions between them.",
          why_audience="Entertaining conversations are part of the brand and travel beyond gaming viewers.",
          why_return="New question every week; viewers suggest the next one.",
          duration_s=45, sound="Original audio."),
    ],
    "talking": [
        A(key="storytime", match=["storytime", "story", "tells", "talking head", "monologue"],
          variants=[
              A(title="Storytime: the most embarrassing thing that happened to me this year",
                record="One real story straight to camera, punchline first.",
                hook="Start with the punchline line, then \"let me explain.\"",
                steps=["Eye-level, one take per beat.", "Captions on.", "End with a question for the comments."],
                beats=["Prompts: the time you waved back at someone who wasn't waving at you; a group chat message sent to the "
                       "wrong person; the worst moment on stream this year (pick the one you can tell best)."],
                caption="let me explain 😭",
                keywords=["storytime", "embarrassing story"],
                tags=["storytime", "embarrassing"]),
          ],
          entertainment="Your delivery is the show.", why_audience="Personality-first content for 18-29 viewers.",
          why_return="Story series build familiarity with you.", duration_s=45, sound="Original audio."),
    ],
    "relatable": [
        A(key="pov_skit", match=["pov", "skit", "relatable", "when you", "be like"],
          variants=[
              A(title="POV: your boy says he's '5 minutes away'",
                record="A short POV skit acting out a situation every friend group knows.",
                hook="On-screen text: the POV line, first frame.",
                steps=["One situation, three beats, escalating.", "Change one prop per character."],
                beats=["Beat 1 (text): \"I'm 5 min away\" while still in the shower. Beat 2: still 5 minutes away, now "
                       "choosing shoes. Beat 3: arrives, says \"y'all ready?\""],
                caption="every friend group has one 😭",
                keywords=["pov skit", "relatable skit"],
                tags=["pov", "skit", "friends"]),
          ],
          entertainment="Recognition: viewers tag the friend who does this.", why_audience="Relatable comedy for young adults.",
          why_return="A recurring cast of 'friend types'.", duration_s=25, sound="Original audio."),
    ],
    "dance": [
        A(key="dance_twist", match=["dance", "dancing", "choreograph"],
          variants=[
              A(title="Trending dance, but I commit to the wrong move",
                record="The current trending hip-hop/R&B dance, with one deliberately wrong move you commit to fully.",
                hook="Hit the strongest beat in the first second.",
                steps=["Full-body framing, phone at chest height.", "Use the sound inside TikTok so it's listed under it."],
                beats=["Do the first 6 counts clean, then commit to one wrong move with a completely straight face.",
                       "Second take for the stitch: the 'correct' version, worse."],
                caption="I know what I did 😭",
                keywords=["dance trend", "new dance"],
                tags=["dancetrend", "dance", "dancechallenge"]),
          ],
          entertainment="Trend + personality: the twist makes it yours.", why_audience="Hip-hop/R&B dance trends reach the ideal viewer.",
          why_return="A weekly 'my version' of the trend.", duration_s=15, sound="The trending sound itself (inside TikTok)."),
    ],
    "streaming": [
        A(key="own_stream_clip", match=["own stream", "their broadcast", "his stream", "her stream", "chat"],
          variants=[
              A(title="The moment chat caught me lacking (my own stream)",
                record="The funniest 20-40 seconds from your own stream VOD, with chat visible when it adds to the joke.",
                hook="Open on the peak moment; rewind only if needed.",
                steps=["Clip from your VOD; crop to vertical with face cam on top.", "Add one line of context text."],
                beats=["Best kind of clip: chat noticing something you didn't (a tab left open, a mic left on, a fail you "
                       "denied); show the chat message on screen right before your reaction."],
                caption="chat was not supposed to see that 😭",
                keywords=["stream highlights", "streamer moments"],
                tags=["streamer", "streamhighlights", "twitch"]),
          ],
          entertainment="Real live moments with you at the center.", why_audience="Streamer culture, your stream.",
          why_return="Brings viewers to your live streams.", duration_s=30, sound="Stream audio."),
    ],
    "lifestyle": [
        A(key="small_streamer_day", match=["day in my life", "vlog", "routine", "behind the scenes"],
          variants=[
              A(title="A day running a small stream",
                record="Setup, going live, the best chat moment and what happened after, as a fast day-in-the-life.",
                hook="Start with the best moment of the day, then 'let me show you how we got here'.",
                steps=["Talk to camera between shots.", "Keep each shot under 3 seconds."],
                beats=["Shots: setup in 3 seconds, 'going live' screen, viewer count (real number, even if small), the best chat "
                       "moment, logging off at 2am."],
                caption="small streamer life 😭",
                keywords=["day in my life", "streamer life"],
                tags=["dayinmylife", "streamerlife"]),
          ],
          entertainment="Personality and access.", why_audience="Lifestyle content from someone in streamer culture.",
          why_return="Viewers follow the journey.", duration_s=40, sound="Original audio + low beat."),
    ],
}


def match(category: str, text: str) -> tuple[dict | None, int]:
    """Best archetype in a category for one video's description (and how many terms matched)."""
    best, hits = None, 0
    t = (text or "").lower()
    for arch in LIBRARY.get(category, []):
        n = sum(1 for m in arch["match"] if m in t)
        if n > hits:
            best, hits = arch, n
    return best, hits


def variant(arch: dict, date_key: str, salt: str = "") -> dict:
    vs = arch["variants"]
    h = int(hashlib.sha256(f"{date_key}:{arch['key']}:{salt}".encode()).hexdigest(), 16)
    return vs[h % len(vs)]


def in_season(arch: dict, month: int) -> bool:
    return month in arch.get("season_months", range(1, 13))

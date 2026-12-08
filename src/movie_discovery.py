"""Topic-led discovery for dramatic scenes from films, separate from reporting."""
import math
import re
from datetime import date
from itertools import zip_longest

from youtube import search_youtube, video_id, youtube_url

CUSTOM = "Custom topic or film"
FEATURED_GENRES = ("Westerns", "War films", "Heroic epics", "Indo-European cultures", "Ancient Egypt",
                   "Mythology", "Euro-American centrism")
TOPICS = {
    "Westerns": (
        "Cowboys, frontier stories, and classic Westerns.", "classic western Tombstone movie clip",
        ("western", "tombstone", "cowboy", "dances with wolves", "high noon", "true grit",
         "the good the bad and the ugly", "once upon a time in the west", "the magnificent seven"),
    ),
    "War films": (
        "Scenes from war films and historical epics.", "The Great Escape war movie scene movieclips",
        ("the great escape", "saving private ryan", "dunkirk", "1917", "war film", "war movie",
         "all quiet on the western front", "hacksaw ridge", "alexander"),
    ),
    "Heroic epics": (
        "Mythic quests, legendary heroes, and historical epics in the spirit of Troy and The Odyssey.",
        "Troy Achilles Hector official movie scene",
        ("troy", "achilles", "odyssey", "odysseus", "ulysses", "beowulf", "the northman", "amleth",
         "alexander", "clash of the titans", "perseus", "jason and the argonauts", "king arthur", "the green knight"),
    ),
    "Euro-American centrism": (
        "Colonial encounters, frontier stories, and whose perspective a film centers.",
        "Dances with Wolves frontier movie clip",
        ("dances with wolves", "last of the mohicans", "the new world", "pocahontas",
         "the mission", "rabbit proof fence", "colonial", "frontier", "colonization"),
    ),
    "Indo-European cultures": (
        "Film portrayals of selected Greek, Persian, Norse, and Indo-Aryan traditions.",
        "Troy Achilles Hector movie scene",
        ("alexander", "gaugamela", "troy", "the northman", "beowulf", "mahabharata",
         "arjuna", "norse", "ancient persia", "indo european", "indo aryan"),
    ),
    "Ancient Egypt": (
        "Films set in or inspired by Egypt, including stories about its mythology.",
        "The Mummy Imhotep Ancient Egypt movie clip",
        ("egypt", "the mummy", "imhotep", "cleopatra", "pharaoh", "horus", "hamunaptra"),
    ),
    "Mythology": (
        "Myth and folklore on screen, from Greek legends to Norse and Egyptian stories.",
        "Clash of the Titans Medusa Greek mythology movie clip",
        ("mythology", "medusa", "perseus", "clash of the titans", "troy", "odyssey",
         "the northman", "beowulf", "hercules", "gods of egypt", "folklore"),
    ),
}

# URLs are linked references, not bundled or downloaded by Discovery.
STARTERS = {
    "Westerns": (
        ("Cr4KHgNuxcA", "Dances with Wolves: To See the Frontier", "Movieclips",
         "A frontier scene from a modern Western."),
        ("lfgQWvhu8s4", "Tombstone: Doc Holliday", "JoBlo Movie Clips",
         "A scene from the 1993 Western."),
    ),
    "War films": (
        ("BaFBFmJG-LI", "The Great Escape: Motorcycle Escape", "Movieclips",
         "A scene from the 1963 POW drama."),
        ("jKVDdMG37ig", "The Great Escape: A Tunnel Setback", "Movieclips",
         "The prisoners run into a setback in this wartime drama."),
    ),
    "Heroic epics": (
        ("e3XdWZi6oRY", "Troy: The Trojan Horse", "Warner Bros. Entertainment",
         "The legendary events at Troy as imagined on screen."),
        ("s0dLRNQ7H9g", "The Northman: I Am Amleth", "Focus Features",
         "A scene drawn from the Scandinavian legend of Amleth."),
    ),
    "Euro-American centrism": (
        ("uNSSfdkcppw", "Dances with Wolves: Stands With a Fist", "Movieclips",
         "A Hollywood Western’s portrayal of a Lakota community."),
        ("Cr4KHgNuxcA", "Dances with Wolves: To See the Frontier", "Movieclips",
         "A frontier scene told from the U.S. cavalry officer’s point of view."),
    ),
    "Indo-European cultures": (
        ("pRSaSwbiMhE", "Alexander: The Start of the Battle of Gaugamela", "ClipZone: High Octane Hits",
         "A dramatization of the Macedonian–Persian encounter."),
        ("ENUAWyC9P60", "Troy: Achilles on the Beach of Troy", "Warner Bros. Entertainment",
         "A modern adaptation of a Greek epic."),
        ("s0dLRNQ7H9g", "The Northman: I Am Amleth", "Focus Features",
         "A film adaptation of the Scandinavian Amleth legend."),
    ),
    "Ancient Egypt": (
        ("YL_90r0J120", "The Mummy: Imhotep", "Movieclips", "Horror fiction inspired by ancient Egypt."),
        ("TzRrEgkfhG8", "The Prince of Egypt: Parting the Red Sea", "Movieclips", "An animated adaptation of the Exodus story."),
    ),
    "Mythology": (
        ("Pr0vsRC9GEQ", "Clash of the Titans: Medusa’s Lair", "Warner Bros. Entertainment",
         "A screen adaptation of the myth of Perseus and Medusa."),
        ("ENUAWyC9P60", "Troy: Achilles on the Beach of Troy", "Warner Bros. Entertainment",
         "A modern adaptation of a Greek epic."),
    ),
}

EXCLUDE = re.compile(r"\b(trailer|teaser|reaction|review|analysis|explained|breakdown|documentary|"
                     r"full movie|full film|fan edit|fan made|ai generated|concept trailer|compilation|"
                     r"behind the scenes|interview|music video|movie recap|all cutscenes|gaming)\b")
SCENE = re.compile(r"\b(scene|clip|excerpt|sneak peek|extended preview)\b")
STOP = {"the", "and", "with", "from", "about", "movie", "film", "scene", "clip", "official", "show", "me", "in"}


def normalize(value):
    return " ".join(re.findall(r"[^\W_]+", value.casefold(), flags=re.UNICODE))


def starter_clips(topic):
    return [{"url": youtube_url(identifier), "title": title, "channel": channel, "why": why}
            for identifier, title, channel, why in STARTERS.get(topic, ())]


def mixed_movie_clips(day=None):
    """Feature the three preferred genres first without losing the other themes."""
    number = (date.today() if day is None else day).toordinal()
    batches = []
    for genre in FEATURED_GENRES:
        rows = starter_clips(genre)
        if rows:
            offset = number % len(rows)
            batches.append([{**row, "genre": genre} for row in (rows[offset:] + rows[:offset])])
    seen = set()
    result = []
    for batch in zip_longest(*batches):
        for row in batch:
            if row and row["url"] not in seen:
                seen.add(row["url"])
                result.append(row)
    return result


def discover_movie_clips(topic, query, search=search_youtube):
    query = " ".join(query.split())[:120]
    topic_data = TOPICS.get(topic)
    if not query and topic_data is None:
        return []
    terms = set(normalize(query).split()) - STOP
    seed = query or topic_data[1]
    request = f"{seed} movie scene" if query else seed
    seen = set()
    ranked = []
    for video in search(request):
        title = str(video.get("title") or "")
        text = normalize(title)
        if not SCENE.search(text) or EXCLUDE.search(text):
            continue
        duration = video.get("duration")
        if type(duration) in (int, float) and not 5 <= duration <= 720:
            continue
        aliases = [alias for alias in (topic_data[2] if topic_data else ()) if f" {alias} " in f" {text} "]
        matches = terms.intersection(text.split())
        if terms and len(matches) < min(2, len(terms)):
            continue
        if not terms and not aliases:
            continue
        try:
            identifier = video_id(video["url"])
        except (KeyError, TypeError, ValueError):
            continue
        if identifier in seen:
            continue
        seen.add(identifier)
        views, likes = video.get("view_count"), video.get("like_count")
        reach = sum(math.log1p(metric) for metric in (views, likes) if type(metric) is int and 0 <= metric <= 10**14)
        ranked.append(((len(matches), sum(len(alias.split()) for alias in aliases), reach),
                       {**video, "url": youtube_url(identifier)}))
    return [video for _, video in sorted(ranked, key=lambda row: row[0], reverse=True)[:8]]

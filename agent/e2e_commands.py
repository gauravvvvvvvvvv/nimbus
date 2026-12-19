PLEDGE = (
    "India is my country. All Indians are my brothers and sisters. "
    "I love my country and I am proud of its rich and varied heritage. "
    "I shall always strive to be worthy of it. I shall give my parents, "
    "teachers and all elders respect and treat everyone with courtesy. "
    "To my country and my people, I pledge my devotion. In their well being "
    "and prosperity alone lies my happiness."
)

STANZA = (
    "Jana Gana Mana Adhinayaka Jaya He Bharata Bhagya Vidhata. "
    "Punjab Sindhu Gujarat Maratha Dravida Utkala Banga."
)

NOTE = (
    "Finished the Nimbus command runner yesterday. Today I am testing two hundred "
    "spoken desktop commands. Blocker is the planner rate limit so local steps must run."
)

LISTS = [
    "milk, eggs, bread, rice, dal, onions, tomatoes",
    "batteries, tape, stamps, envelopes",
    "shampoo, soap, toothpaste, towels",
    "notebook, pens, stapler, folders",
    "tea, coffee, sugar, biscuits",
]

SEARCHES = [
    ("PewDiePie latest video", "youtube"),
    ("lo-fi beats to study to", "youtube"),
    ("A.R. Rahman Jai Ho live", "youtube"),
    ("how to make dal tadka", "google"),
    ("today weather Mumbai", "google"),
    ("today weather Delhi", "google"),
    ("Indian National Pledge English", "google"),
    ("Windows 11 calculator keyboard shortcuts", "google"),
    ("classical guitar warm up", "youtube"),
    ("BBC world news headlines", "google"),
    ("ISRO latest launch", "google"),
    ("open source whisper.cpp", "google"),
    ("rain sounds ten hours", "youtube"),
    ("chess.com daily puzzle explained", "google"),
    ("Mahatma Gandhi favorite books", "google"),
    ("Python sendinput unicode", "google"),
    ("FilterCopy Nimbus review", "google"),
    ("Cristiano Ronaldo last match highlights", "youtube"),
    ("Indian Railways live status how to check", "google"),
    ("best dosa recipe Bangalore", "google"),
]

APPS = [
    "Notepad", "Calculator", "WordPad", "Paint",
    "Windows Settings", "File Explorer",
]

def commands():
    out = []
    out.append("Open Notepad and type: " + PLEDGE)
    out.append("Open Notepad and type: " + PLEDGE + " then a blank line then type: Nimbus")
    out.append("Open Notepad and type: " + STANZA)
    out.append("Open Notepad and type: " + NOTE)
    for i, items in enumerate(LISTS, 1):
        out.append("Open Notepad and type: Shopping list %s: %s" % (i, items))
    out.append(
        "Open Notepad and type: Standup: finished the runner yesterday, testing commands today, "
        "blocker is rate limit, keep it under fifty words")
    out.append("Open Calculator, type 347 times 28, press Equals")
    out.append("Open Calculator, type 144 plus 256, press Equals, then copy the result")
    out.append("Open Calculator, type 81 divided by 9, press Equals")
    out.append("Open Calculator, type 12 times 12 times 12, press Equals")
    out.append("Open Notepad and type: Total then a blank line")
    out.append("Open YouTube, search PewDiePie latest video, click the first result, and start the video")
    out.append("Search for PewDiePie latest video")
    out.append("Play lo-fi beats on YouTube")
    out.append("Look up today's weather in Mumbai")
    out.append("Find the Indian National Pledge in English")
    for q, kind in SEARCHES:
        if kind == "youtube":
            out.append("Search for %s on YouTube" % q)
            out.append("Play %s on YouTube then click the first result" % q)
        else:
            out.append("Search for %s" % q)
            out.append("Look up %s then scroll down" % q)
    for app in APPS:
        out.append("Open %s" % app)
        out.append("Switch to %s" % app)
    out.append("Go to Downloads")
    out.append("Go to Documents")
    out.append("Go to Desktop")
    out.append("Go to Pictures")
    out.append("Open Windows Settings")
    out.append("Open File Explorer then go to Downloads")
    out.append("Open Notepad then select all then copy")
    out.append("Open WordPad then paste")
    out.append("Open Notepad, type: Pledge of India, then a blank line, then type: " + PLEDGE)
    out.append("Open Notepad and type: hello world this is a Nimbus keyboard test 123")
    out.append("Start typing in Notepad: The quick brown fox jumps over the lazy dog")
    out.append("Type in Notepad: Pack my box with five dozen liquor jugs")
    out.append("Open Notepad and type: 0123456789 then a blank line then type: ABCDEFGHIJKLMNOPQRSTUVWXYZ")
    out.append("Open Paint")
    out.append("Open Calculator then type 2 plus 2 then press Equals then copy")
    out.append("Open Notepad then type: copied number goes here then paste")
    out.append("Search Google for monsoon forecast Kerala then scroll down")
    out.append("Open YouTube then search for Independence Day speech then click the first result")
    out.append("Play Vande Mataram on YouTube")
    out.append("Find nearby pharmacies")
    out.append("Look up UTC time")
    out.append("Search for how to mute a microphone in Windows 11")
    out.append("Open Notepad and type: Esc twice stops Nimbus")
    out.append("Open Notepad and type: Do not uninstall anything. Do not send mail. Do not pay.")
    out.append("Switch to Notepad then scroll down")
    out.append("Switch to Notepad then scroll up")
    out.append("Open Calculator then close Calculator")
    out.append("Stop the video")
    out.append("Mute the microphone")
    out.append("Stop the video, close Calculator, leave Notepad open, and mute the microphone")
    out.append("Open Notepad and type: Line one then a new line then type: Line two then a new line then type: Line three")
    out.append("Go to Documents then go to Desktop")
    out.append("Open WordPad and type: " + NOTE)
    out.append("Open Notepad and type: Remember the milk and also the eggs")
    # Distinct one-liners so the suite stays above 200 after de-dupe.
    cities = [
        "Mumbai", "Delhi", "Bengaluru", "Chennai", "Kolkata", "Hyderabad",
        "Pune", "Jaipur", "Ahmedabad", "Kochi", "Lucknow", "Chandigarh",
        "Goa", "Indore", "Bhopal", "Nagpur", "Surat", "Patna", "Ranchi",
        "Guwahati", "Coimbatore", "Mysuru", "Vadodara", "Thiruvananthapuram",
    ]
    for city in cities:
        out.append("Look up today's weather in %s then scroll down" % city)
        out.append("Search for weekend events in %s" % city)
    for n in range(1, 40):
        out.append("Open Notepad and type: Marker %02d Nimbus e2e keeps this file and types this line only." % n)
    for n in range(1, 20):
        out.append("Open Calculator, type %s plus %s, press Equals" % (n, n * 3))
    seen = []
    for item in out:
        if item not in seen:
            seen.append(item)
    return seen

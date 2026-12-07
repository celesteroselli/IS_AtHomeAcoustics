import argparse
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
#Questions to ask user
QUESTIONS = [
    ("Source", "Which file contains the scan? For a multi-mesh scan, identify all pieces."),
    ("Scale and orientation", "What units and up direction does the scan use? Give a measured distance with both endpoints, such as the inside edges of a particular doorway. Include a second measurement or ceiling height if available."),
    ("Footprint", "How does the floor plan run? Identify alcoves, angled or curved walls, and spaces connected to this room."),
    ("Floor and ceiling", "Where do floor or ceiling heights change? Describe slopes, steps, beams or missing areas and give their locations and heights if known."),
    ("Levels and voids", "Are there stairs, balconies, platforms, or lofts? Which spaces above, below or beside them should sound travel through?"),
    ("Openings", "For each door, window or passage, where is it and was it open or closed in the simulated condition? For an open connection, how much of the space beyond it was scanned?"),
    ("Objects", "Which furniture, fixtures, curtains or railings should remain, be simplified or be removed?"),
    ("Scan errors", "Which holes, doubled surfaces or stray geometry are scan errors? Which gaps are real? Identify locations or give annotated photo filenames."),
    ("Detail and surface groups", "What detail matters for your study? Which surfaces need separate material assignments in I-Simpa?"),
    ("Checks", "Which dimensions, clearances or lines of sight should the finished geometry reproduce? Give locations, values and acceptable errors if known."),
]

#Takes all the arguments from LLM conversation and input and saves it for new room folder
def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("name", help="Room name to use for its folder")
    parser.add_argument("--blank", action="store_true", help="Fill in room.md later")
    args = parser.parse_args()
    slug = re.sub(r"[^\w-]+", "-", args.name.strip()).strip("-")
    if not slug:
        parser.error("Choose a room name containing letters or digits.")
    room = ROOT / "rooms" / slug
    if room.exists():
        parser.error(f"{room} already exists. Edit its room.md or choose a new name.")
    room.mkdir(parents=True)
    (room / "input").mkdir()
    brief = room / "room.md"
    answers = {}
    def save():
        sections = [f"# {args.name.strip()}", "Use ‘unknown’ for uncertain details and ‘none’ for absent features."]
        for title, question in QUESTIONS:
            sections.extend([f"## {title}", question, answers.get(title) or "[unanswered]"])
        brief.write_text("\n\n".join(sections) + "\n", encoding="utf-8")
    save()
    print(f"Brief: {brief}\nScan and photos: {room / 'input'}")
    if not args.blank:
        for title, question in QUESTIONS:
            answers[title] = input(question + "\n> ").strip()
            save()

if __name__ == "__main__":
    main()

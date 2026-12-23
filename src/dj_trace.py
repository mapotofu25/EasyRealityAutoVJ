"""Read older control replay files. Recording has been retired."""
import json

from dj_selection import DeckState, DeckSelector


def replay(rows):
    selector = DeckSelector()
    for row in rows:
        if row.get("reset"):
            selector = DeckSelector()
        decks = {int(i): DeckState(d["playing"], d["audible"], d["contribution"], d["paused"])
                 for i, d in row["decks"].items()}
        yield selector.update(decks, row["t"], connected=row["connected"], locked_deck=row["locked"])


if __name__ == "__main__":
    import sys
    with open(sys.argv[1], encoding="utf-8") as stream:
        for choice in replay(json.loads(line) for line in stream):
            print(choice)

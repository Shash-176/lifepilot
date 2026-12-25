"""An exam of everyday requests, for LifePilot with real models: typed, and said out loud.

    python -m exam                    # every case, typed, with the chat model in .env
    python -m exam --aloud            # the cases that are also spoken, through the real voice model
    python -m exam --only money       # the cases whose name contains a word
    python -m exam --rehearse         # no model at all: checks the exam itself, and every step it expects
    python -m exam --env ../.env      # with the keys from another folder, to try a new version beside the running one

Each case gets a LifePilot of its own, about a made-up person, in an empty folder that's deleted afterwards. Your own
data is never opened. Only the keys and model names come from .env. What's checked is what changed in the ledger and on
the made-up phone, not only what it said.
"""

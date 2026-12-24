"""Milestone 5: check hospital records against an SOP, with no AI anywhere in this package.

policy.py   read a rules file, and choose the version in force for a month
records.py  sort every record into counted, excluded, unusable or duplicate
engine.py   judge the 85% waiting-time target, and work out what could change the result
store.py    save results in Postgres, where they are never changed
"""

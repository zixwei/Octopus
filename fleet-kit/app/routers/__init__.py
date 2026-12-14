"""APIRouter modules split out of app.main (P2 hub split).

main.py keeps app creation, startup hooks and the remaining
routes; each router here owns one domain and is included by
main. Route paths/auth are unchanged.
"""

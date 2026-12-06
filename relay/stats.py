"""Internal Ask Tia statistics from the relay's database: badges, usage and the most asked questions.
    set -a; source ~/.tia/.env; set +a; python relay/stats.py [days=30]"""
import os, re, sys
from collections import Counter
import psycopg

days = int(sys.argv[1]) if len(sys.argv) > 1 else 30
db = psycopg.connect(os.environ["TIA_DATABASE_URL"], autocommit=True)
q = lambda sql, *a: db.execute(sql, a).fetchall()
REAL = "fw is distinct from 'sim'"   # simulator devices (relay/sim.py) are left out
REAL_Q = f"device in (select id from devices where {REAL})"

total, recent, new = q(f"""select count(*), count(*) filter (where last_seen > now() - make_interval(days => %s)),
                           count(*) filter (where created > now() - make_interval(days => %s)) from devices where {REAL}""", days, days)[0]
print(f"Badges registered: {total} (active in the last {days} days: {recent}, new: {new})")
print(f"\nDaily usage, last {days} days (UTC):")
for day, badges, convs, minutes in q(f"""select date_trunc('day', started)::date, count(distinct device), count(*),
        round(sum(extract(epoch from (coalesce(ended, beat) - started))) / 60, 1) from conversations
        where started > now() - make_interval(days => %s) and {REAL_Q} group by 1 order by 1 desc""", days):
    print(f"  {day}  {badges:3} badges  {convs:4} conversations  {minutes:7} min")

rows = q(f"select text, query, lang, source from questions where at > now() - make_interval(days => %s) and {REAL_Q}", days)
print(f"\nQuestions in the last {days} days: {len(rows)}  by source {dict(Counter(r[3] for r in rows))}  "
      f"by language setting {dict(Counter(r[2] for r in rows))}")
# The English search query is a normalized form of the question (non-English questions are rewritten to English).
norm = lambda s: " ".join(re.findall(r"[a-z0-9]+", (s or "").lower()))
top = Counter(norm(query) or norm(text) for text, query, _, _ in rows)
example = {}
for text, query, _, _ in rows: example.setdefault(norm(query) or norm(text), text)
print("\nMost asked (by search query):")
for key, n in top.most_common(25): print(f"  {n:4}  {key[:60]:60}  e.g. {example[key][:50]!r}")

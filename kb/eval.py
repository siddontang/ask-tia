"""Run a fixed set of questions through relay/search.py and print the top hits (eyeball check).
   python kb/eval.py"""
import os, time, psycopg, sys
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "../relay")); from search import Searcher
Q = [  # (english query the model would send, original question)
 ("how does TiDB scale out", "TiDB 怎么扩容？"),
 ("is TiDB compatible with MySQL", "TiDB 兼容 MySQL 吗？"),
 ("what is TiDB Cloud Starter", "TiDB Cloud Starter 是什么？"),
 ("vector search in TiDB", "TiDB 支持向量检索吗？"),
 ("HTAP TiFlash real-time analytics", "TiDB 怎么同时做交易和分析？"),
 ("TiDB architecture components TiKV PD", "TiDB 的架构是什么样的？"),
 ("high availability automatic failover Raft", "TiDB 挂了一个节点会怎么样？"),
 ("scale to zero pricing request units", "空闲的时候也收钱吗？"),
 ("migrate from MySQL to TiDB", "怎么从 MySQL 迁移到 TiDB？"),
 ("backup and restore", "怎么备份数据？"),
 ("distributed transactions isolation level", "TiDB 的事务隔离级别是什么？"),
 ("auto increment primary key hotspot", "为什么不建议用自增主键？"),
 ("free tier limits TiDB Cloud Starter", "免费版有什么限制？"),
 ("connect to TiDB Cloud from Python", "Python 怎么连 TiDB Cloud？"),
 ("full-text search", "TiDB 支持全文检索吗？"),
 ("what is TiDB", "TiDB とは何ですか？"),
]
S = Searcher(os.environ["TIA_DATABASE_URL"])
for en, orig in Q:
    t = time.time(); rows = S.search(en, orig, k=3)
    print(f"\n[{(time.time()-t)*1000:.0f} ms] {orig}")
    for title, sec, url, body in rows: print(f"   - {title} / {sec}")

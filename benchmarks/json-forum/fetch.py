"""Cache a minimal, local-only projection from public V2EX discussion APIs."""
import hashlib
import json
import os
import statistics
from pathlib import Path
from urllib.request import urlopen

CACHE = Path(__file__).resolve().parents[2] / ".work/caches/json-forum"
TOPICS = (1266813, 1266877, 1266945)
SNAPSHOT = CACHE / "messages.json"

def fetch(topic):
    def get(path):
        with urlopen("https://www.v2ex.com/api/" + path, timeout=20) as r:
            return json.load(r)
    post, = get(f"topics/show.json?id={topic}")
    replies = get(f"replies/show.json?topic_id={topic}")
    if post["id"] != topic or not replies or any(x["topic_id"] != topic for x in replies):
        raise ValueError(f"Unexpected data for {topic}")
    return [dict(topic_id=topic, created=x["created"], content=x["content"])
            for x in [post, *replies]]

def load(snapshot=SNAPSHOT):
    threads = json.loads(snapshot.read_bytes())
    if len(threads) != len(TOPICS):
        raise ValueError("Wrong number of threads")
    for topic, thread in zip(TOPICS, threads):
        if len(thread) < 2 or any(x["topic_id"] != topic or type(x["created"]) is not int
                                 or not isinstance(x["content"], str) for x in thread):
            raise ValueError(f"Invalid cached thread {topic}")
    return threads

def describe(threads, snapshot=SNAPSHOT):
    bodies = [x["content"] for thread in threads for x in thread]
    lengths = sorted(len(x.encode()) for x in bodies)
    text = "".join(bodies)
    return dict(sha256=hashlib.sha256(snapshot.read_bytes()).hexdigest(),
                threads={str(t):len(x)-1 for t,x in zip(TOPICS,threads)},
                messages=len(bodies), bytes=sum(lengths),
                median_bytes=statistics.median(lengths), p95_bytes=lengths[int(.95*len(lengths))],
                max_bytes=max(lengths), nonascii_messages=sum(not s.isascii() for s in bodies),
                mixed_messages=sum(not s.isascii() and any(c.isascii() for c in s) for s in bodies),
                supplementary_messages=sum(any(ord(c)>65535 for c in s) for s in bodies),
                escape_messages=sum(any(c in '"\\' or ord(c)<32 for c in s) for s in bodies),
                nonascii_bytes=sum(c>=128 for c in text.encode()))


def encode(threads):
    """Frame the inputs and independent compact JSON oracles for replay.cpp."""
    data = bytearray()

    def field(value):
        raw = str(value).encode("utf-8")
        data.extend(str(len(raw)).encode() + b"\n" + raw)

    def expected(value):
        field(json.dumps(value, ensure_ascii=False, separators=(",", ":")))

    field(len(threads))
    messages = []
    for thread in threads:
        field(len(thread))
        for msg in thread:
            messages.append(msg)
            for key in ("topic_id", "created", "content"):
                field(msg[key])
    for msg in messages:
        expected(msg["content"])
    for msg in messages:
        expected(msg)
    for thread in threads:
        expected(thread)
    control = "中文测试😀" * 256
    field(control)
    expected(control)
    return bytes(data)


if __name__ == "__main__":
    os.umask(0o077)
    CACHE.mkdir(parents=True, exist_ok=True)
    if not SNAPSHOT.exists():
        data = [fetch(t) for t in TOPICS]
        with SNAPSHOT.open("x", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, separators=(",",":"))
    print(json.dumps(describe(load()),indent=2))

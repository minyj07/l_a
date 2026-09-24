"""외부 프로그램 예시: 표준입력으로 JSON 을 받고 표준출력으로 JSON 결과를 출력."""
import json
import re
import sys

data = json.loads(sys.stdin.buffer.read().decode("utf-8"))
urls = re.findall(r"https?://\S+", data.get("text", ""))
score = min(0.7, 0.1 * len(urls)) if len(urls) >= 3 else 0.0
print(json.dumps({"score": score, "category": "other", "message": f"본문 URL {len(urls)}개"}, ensure_ascii=False))

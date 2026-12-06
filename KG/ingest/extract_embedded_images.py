import re, base64, sys, pathlib

md = pathlib.Path(sys.argv[1])
out = pathlib.Path(sys.argv[2])
out.mkdir(parents=True, exist_ok=True)

text = md.read_text(encoding="utf-8")
pat = re.compile(r"data:image/(\w+);base64,([A-Za-z0-9+/=]+)")

for i, m in enumerate(pat.finditer(text), 1):
    ext = "jpg" if m.group(1) == "jpeg" else m.group(1)
    path = out / f"img_{i:02d}.{ext}"
    path.write_bytes(base64.b64decode(m.group(2)))
    before = text[max(0, m.start() - 80):m.start()].replace("\n", " ")
    print(f"{path}  {path.stat().st_size} bytes  | text just before: ...{before}")

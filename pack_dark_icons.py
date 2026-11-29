import json, zipfile, os
rel = json.load(open("outputs/relics.json", encoding="utf-8"))
ids = [r["id"] for r in rel if r["element"] == "Dark"]
with zipfile.ZipFile("dark-icons.zip", "w") as z:
    for i in ids:
        p = f"outputs/relic-icon-cache/{i}.webp"
        if os.path.exists(p):
            z.write(p, f"{i}.webp")
print("zapisano dark-icons.zip")
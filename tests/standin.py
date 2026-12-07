import math, struct, sys, xml.etree.ElementTree as E, json
from pathlib import Path

if Path(sys.argv[0]).name == "claude":
    text = sys.stdin.read()
    assert "User message:" in text
    if "second turn" in text:
        assert "--resume" in sys.argv
    for e in [
        dict(
            type="assistant",
            session_id="test",
            message=dict(content=[dict(type="text", text="Which doors are closed?")]),
        ),
        dict(type="result", result="OK"),
    ]:
        print(json.dumps(e))
    sys.exit()
r = E.parse(sys.argv[1])
folder = Path(r.getroot().get("workingdirectory"))
bands = [
    int(b.get("freq"))
    for b in r.findall("simulation/freq_enum/bfreq")
    if b.get("docalc") == "1"
]
assert (
    len(bands) == 6
    and (folder / "mesh.cbin").is_file()
    and (folder / "tetramesh.mbin").is_file()
)


def report(p, labels, cols):
    p.parent.mkdir(parents=True, exist_ok=True)
    b = struct.pack("<5i", 2, 0, 0, len(cols) + 1, 0)
    for k, name, data in [
        (52, "TC", b"".join(struct.pack("50s", s.encode()) for s in labels))
    ] + [(50, n, struct.pack("<%df" % len(v), *v)) for n, v in cols]:
        b += (
            struct.pack("<h2xiqq255sx", k, len(labels), len(data), 0, name.encode())
            + data
        )
    p.write_bytes(b)


if Path(sys.argv[0]).name == "spps":
    for rec in r.findall("recepteursp/recepteur_ponctuel"):
        report(
            folder / "Punctual receivers" / rec.get("lbl") / "Sound level.recp",
            [str(10 * i + 10) + " ms" for i in range(200)],
            [(str(h) + " Hz", [math.exp(-i * 0.1) for i in range(200)]) for h in bands],
        )
else:
    times = [
        1
        / (
            0.1
            + sum(
                float(b.get("absorb")) * 4
                for b in r.findall(
                    "surface_absorption_enum/type_surface/bfreq[@freq='%s']" % h
                )
            )
        )
        for h in bands
    ]
    report(
        folder / "test.gabe", [str(h) + " Hz" for h in bands], [("TR_Sabine", times)]
    )

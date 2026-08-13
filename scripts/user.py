import hashlib

def bake(seed, size=200):
    digest = hashlib.sha256(seed.encode("utf-8")).digest()

    # Color derived from seed
    r = 80 + digest[0] % 176
    g = 80 + digest[1] % 176
    b = 80 + digest[2] % 176
    color = f"rgb({r},{g},{b})"

    cells = []

    # 5x5 mirrored grid:
    # generate only left 3 columns, mirror the first 2
    bit = 0

    for y in range(5):
        row = []

        for x in range(3):
            byte = digest[3 + bit // 8]
            enabled = (byte >> (bit % 8)) & 1
            row.append(enabled)
            bit += 1

        row = row + row[-2::-1]

        for x, enabled in enumerate(row):
            if enabled:
                cells.append(
                    f'<rect x="{x * 20}" y="{y * 20}" '
                    f'width="20" height="20" fill="{color}"/>'
                )

    return f"""<svg xmlns="http://www.w3.org/2000/svg"
        viewBox="0 0 100 100"
        width="{size}" height="{size}">
        {''.join(cells)}
    </svg>"""

def create_avatar(target, name):
    svg = bake(name)
    with open(target, "w", encoding="utf-8") as f:
        f.write(svg)

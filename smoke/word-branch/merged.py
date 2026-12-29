"""A PDF of tables with merged cells (a header over 3 columns, a cell over 3 rows), N pages."""
import sys, pymupdf
n, out = int(sys.argv[1]), sys.argv[2]
doc = pymupdf.open()
R, C, x0, y0, w, h = 8, 5, 60, 80, 95, 40
for p in range(n):
    page = doc.new_page()
    for t in range(2):
        oy = y0 + t * (R * h + 40)
        X = [x0 + i * w for i in range(C + 1)]; Y = [oy + j * h for j in range(R + 1)]
        def line(a, b): page.draw_line(a, b, color=(0, 0, 0), width=0.8)
        for j, y in enumerate(Y):          # horizontal lines, skipping inside the vertical merge (rows 2-4, col 0)
            if j in (3, 4): line((X[1], y), (X[-1], y))
            else: line((X[0], y), (X[-1], y))
        for i, x in enumerate(X):          # vertical lines, skipping inside the header merge (row 0, cols 0-2)
            if i in (1, 2): line((x, Y[1]), (x, Y[-1]))
            else: line((x, Y[0]), (x, Y[-1]))
        page.insert_text((X[0] + 6, Y[0] + 25), f"Header {p}-{t} over three columns", fontsize=10)
        page.insert_text((X[0] + 6, Y[3] + 25), "Merged rows", fontsize=10)
        for j in range(R):
            for i in range(C):
                if (j == 0 and i < 3) or (2 <= j <= 4 and i == 0): continue
                page.insert_text((X[i] + 6, Y[j] + 25), f"{p}.{t}.{j}.{i}", fontsize=10)
doc.save(out)

"""把可见画面收成带颜色的格子，并按输入横线对齐比较。"""


_FIELDS = ("fg", "bg", "bold", "reverse", "italics", "underscore")


def capture(screen):
    grid = []
    for row in range(screen.lines):
        line = []
        for column in range(screen.columns):
            cell = screen.buffer[row][column]
            line.append((cell.data, cell.fg, cell.bg, cell.bold, cell.reverse, cell.italics, cell.underscore))
        grid.append(tuple(line))
    return tuple(grid)


def mask_status(grid):
    index = _last_content(grid)
    if index is None:
        return grid
    masked = [list(row) for row in grid]
    masked[index] = [(_placeholder(cell[0]), *cell[1:]) for cell in masked[index]]
    return tuple(tuple(row) for row in masked)


def rule_index(grid):
    found = None
    for index, row in enumerate(grid):
        text = "".join(cell[0] for cell in row).strip()
        if len(text) >= 8 and set(text) == {"─"}:
            found = index
    return found


def diff(before, after):
    left, right = mask_status(before), mask_status(after)
    shift = _shift(left, right)
    runs = []
    for row_index, row in enumerate(right):
        source = row_index - shift
        previous = left[source] if 0 <= source < len(left) else None
        runs.extend(_runs(row_index, previous, row))
    return runs


def _shift(before, after):
    left, right = rule_index(before), rule_index(after)
    if left is None or right is None:
        return 0
    return right - left


def _last_content(grid):
    for index in range(len(grid) - 1, -1, -1):
        if any(cell[0] not in {"", " "} for cell in grid[index]):
            return index
    return None


def _placeholder(char):
    return "x" if char not in {"", " "} else char


def _runs(row_index, previous, row):
    runs = []
    start = None
    signature = None
    text = ""
    for column, cell in enumerate(row):
        prior = previous[column] if previous is not None and column < len(previous) else None
        change = _change(prior, cell)
        if change is None:
            if start is not None:
                runs.append({"row": row_index, "column": start, "text": text, "changes": signature})
            start, signature, text = None, None, ""
            continue
        if change != signature:
            if start is not None:
                runs.append({"row": row_index, "column": start, "text": text, "changes": signature})
            start, signature, text = column, change, ""
        text += cell[0]
    if start is not None:
        runs.append({"row": row_index, "column": start, "text": text, "changes": signature})
    return runs


def _change(prior, cell):
    if prior is None and cell[0] in {"", " "} and cell[1:] == ("default", "default", False, False, False, False):
        return None
    changes = {}
    if prior is None or prior[0] != cell[0]:
        changes["char"] = (None if prior is None else prior[0], cell[0])
    for offset, name in enumerate(_FIELDS, start=1):
        before = None if prior is None else prior[offset]
        if before != cell[offset]:
            changes[name] = (before, cell[offset])
    return changes or None

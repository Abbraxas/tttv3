"""Pure game logic: board, rules, bot AI and stats. No Telegram code here."""
import json
import os
import random
import time

LINES = [(0, 1, 2), (3, 4, 5), (6, 7, 8), (0, 3, 6), (1, 4, 7), (2, 5, 8), (0, 4, 8), (2, 4, 6)]
BOT_ID = -1
STALE_AFTER = 30 * 60


class Game:
    def __init__(self, chat_id: int, uid: int, name: str):
        self.chat_id = chat_id
        self.msg_id = None
        self.is_photo = False
        self.p = {"X": {"id": uid, "name": name, "wins": 0}, "O": {"id": None, "name": None, "wins": 0}}
        self.level = None          # "easy" / "hard" when playing against the bot
        self.pal = -1              # last image palette, so every edit looks different
        self.reset()

    def reset(self):
        self.board = [""] * 9
        self.turn = "X"
        self.winner = None
        self.line = ()
        self.over = False
        self.moves = []            # (cell, symbol)
        self.counted = False
        self.touch()

    def touch(self):
        self.last_active = time.time()

    @property
    def stale(self) -> bool:
        return time.time() - self.last_active > STALE_AFTER

    @property
    def ready(self) -> bool:
        return self.p["O"]["id"] is not None

    def symbol_of(self, uid):
        for s in "XO":
            if self.p[s]["id"] == uid:
                return s
        return None

    def play(self, cell: int, symbol: str) -> bool:
        if self.over or not 0 <= cell < 9 or self.board[cell]:
            return False
        self.board[cell] = symbol
        self.moves.append((cell, symbol))
        self.touch()
        for line in LINES:
            if all(self.board[i] == symbol for i in line):
                self.winner, self.line, self.over = symbol, line, True
                self.p[symbol]["wins"] += 1
                return True
        if len(self.moves) == 9:
            self.over = True
        else:
            self.turn = "O" if symbol == "X" else "X"
        return True

    def bot_turn(self) -> bool:
        return self.level is not None and not self.over and self.turn == "O"


def _score(board, me, you, turn, depth):
    for line in LINES:
        if all(board[i] == me for i in line):
            return 10 - depth
        if all(board[i] == you for i in line):
            return depth - 10
    if all(board):
        return 0
    moves = [i for i in range(9) if not board[i]]
    results = []
    for i in moves:
        board[i] = turn
        results.append(_score(board, me, you, you if turn == me else me, depth + 1))
        board[i] = ""
    return max(results) if turn == me else min(results)


def bot_move(board, level="hard", me="O", you="X") -> int:
    free = [i for i in range(9) if not board[i]]
    if level == "easy" and random.random() < 0.65:
        return random.choice(free)
    best, picks = -99, []
    for i in free:
        board[i] = me
        s = _score(board, me, you, you, 1)
        board[i] = ""
        if s > best:
            best, picks = s, [i]
        elif s == best:
            picks.append(i)
    return random.choice(picks)


class Stats:
    """Wins, losses and draws per player. Saved to a file when possible."""

    def __init__(self, path):
        self.path, self.data = path, {}
        try:
            with open(path, encoding="utf-8") as f:
                self.data = json.load(f)
        except (OSError, ValueError):
            pass

    def record(self, game: Game):
        if game.counted or not game.over:
            return
        game.counted = True
        for s in "XO":
            pid = game.p[s]["id"]
            if pid in (None, BOT_ID):
                continue
            row = self.data.setdefault(str(pid), {"name": "", "w": 0, "l": 0, "d": 0})
            row["name"] = game.p[s]["name"] or row["name"]
            row["id"] = pid
            row["w" if game.winner == s else "d" if not game.winner else "l"] += 1
        try:
            with open(self.path, "w", encoding="utf-8") as f:
                json.dump(self.data, f)
        except OSError:
            pass

    def of(self, uid):
        return self.data.get(str(uid), {"name": "", "w": 0, "l": 0, "d": 0})

    def top(self, n=10):
        return sorted(self.data.values(), key=lambda r: (-r["w"], r["l"]))[:n]

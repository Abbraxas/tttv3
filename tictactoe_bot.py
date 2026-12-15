#!/usr/bin/env python3
"""Axiom Tic-Tac-Toe Bot: Bot API rich messages, colour buttons, premium emoji, live board image, play vs bot."""
import asyncio
import html
import io
import logging
import os
import threading
import unicodedata
from http.server import BaseHTTPRequestHandler, HTTPServer

from dotenv import load_dotenv
from telegram import InlineKeyboardButton, InlineKeyboardMarkup, InputMediaPhoto, BotCommand, Update
from telegram.constants import ParseMode
from telegram.error import BadRequest
from telegram.ext import Application, CallbackQueryHandler, CommandHandler, ContextTypes

import board
import rich
from game import BOT_ID, Game, Stats, bot_move
from ui import IDS, _norm

load_dotenv()
logging.basicConfig(format="%(asctime)s - %(levelname)s - %(message)s", level=logging.INFO)
log = logging.getLogger("ttt")

TOKEN = os.getenv("TELEGRAM_BOT_TOKEN") or os.getenv("BOT_TOKEN") or ""
OWNER_ID = int(os.getenv("OWNER_ID") or 0)
OWNER_USERNAME = (os.getenv("OWNER_USERNAME") or "").lstrip("@")
IMAGE_MODE = os.getenv("GAME_IMAGE", "1").lower() not in ("0", "false", "off", "no")
STATS = Stats(os.getenv("STATS_FILE", "stats.json"))
GAMES: dict[int, Game] = {}
SESSIONS: dict[int, int] = {}
LOCKS: dict[int, asyncio.Lock] = {}
LINKS = {"owner": None, "channel": None, "group": None, "bot": ""}
ICONS_OK = True


def link(value):
    value = (value or "").strip()
    if not value:
        return None
    return value if value.startswith("http") else "https://t.me/" + value.lstrip("@")


def esc(x) -> str:
    return html.escape(str(x or ""), quote=False)


FILLERS = set("\u2800\u3164\u115f\u1160\uffa0\u200b\u2060\ufeff\u00ad")


def clean_name(user, fallback="Player"):
    """The Telegram name exactly as the person set it. Blank 'invisible' names fall back to @username or Player N."""
    raw = " ".join(x for x in (user.first_name, getattr(user, "last_name", None)) if x)
    name = "".join(ch for ch in raw if ch not in FILLERS and unicodedata.category(ch) != "Cc").strip()
    if any(not ch.isspace() and unicodedata.category(ch) not in ("Zs", "Mn", "Me", "Cf") for ch in name):
        return name[:40]
    username = getattr(user, "username", None)
    return f"@{username}" if username else fallback


def short(name, n=16):
    return name if len(name) <= n else name[:n - 1] + "\u2026"


def mention(uid, name):
    return f'<a href="tg://user?id={uid}">{esc(name)}</a>' if uid and uid != BOT_ID else f"<b>{esc(name)}</b>"


def btn(label, cb=None, icon=None, style="primary", url=None):
    extra = {"style": style} if style else {}
    cid = IDS.get(_norm(icon)) if icon else None
    if cid and ICONS_OK:
        extra["icon_custom_emoji_id"] = cid
    return InlineKeyboardButton(label, callback_data=cb, url=url, api_kwargs=extra or None)


# ---------------------------------------------------------------- game screens
def name_of(game, s):
    return game.p[s]["name"] or "Waiting..."


def game_text(game: Game) -> str:
    x, o = game.p["X"], game.p["O"]
    p2 = mention(o["id"], o["name"]) if game.ready else "<i>waiting...</i>"
    text = f"\U0001F3AE <b>Tic-Tac-Toe</b>  \u00B7  {x['wins']} : {o['wins']}\n\u274C {mention(x['id'], x['name'])}  vs  \u2B55 {p2}\n"
    if game.winner:
        w = game.p[game.winner]
        return text + f"\u2728 <b>{mention(w['id'], w['name'])} wins!</b>"
    if game.over:
        return text + "\U0001F499 <b>It's a draw!</b>"
    if not game.ready:
        return text + "\u26A1 <b>Waiting for Player 2</b>\n<i>Tap Join, or play the bot.</i>"
    cur = game.p[game.turn]
    return text + f"\u26A1 {mention(cur['id'], cur['name'])}'s turn" + (f"  \u00B7  \U0001F9E0 {game.level}" if game.level else "")


BLANK = "\u2800"          # invisible text, so a button can show only its premium emoji


def cell_button(game: Game, i: int):
    s = game.board[i]
    if not s:
        return btn(BLANK, f"c:{i}", None, "primary")
    icon = "\u274C" if s == "X" else "\u2B55"
    has_icon = ICONS_OK and IDS.get(_norm(icon))
    return btn(BLANK if has_icon else s, f"c:{i}", icon, "danger" if s == "X" else "success")


def game_keyboard(game: Game) -> InlineKeyboardMarkup:
    rows = [[cell_button(game, r * 3 + c) for c in range(3)] for r in range(3)]
    if game.over:
        rows.append([btn("Play Again", "again", "\U0001F525", "success"), btn("Stats", "stats", "\U0001F4CC", "primary"),
                     btn("End", "end", "\U0001F480", "danger")])
    elif not game.ready:
        rows.append([btn("Join Game", "join", "\u2705", "success")])
        rows.append([btn("Bot: Easy", "bot:easy", "\U0001F9E0", "primary"), btn("Bot: Hard", "bot:hard", "\U0001F9E0", "danger")])
        rows.append([btn("Cancel", "end", "\U0001F480", "danger")])
    else:
        cur = game.p[game.turn]
        rows.append([btn(f"{short(cur['name'])}'s turn", "status", "\u26A1", "danger" if game.turn == "X" else "success")])
        rows.append([btn("Restart", "again", "\U0001F525", "primary"), btn("Stats", "stats", "\U0001F4CC", "primary"),
                     btn("End", "end", "\U0001F480", "danger")])
    return InlineKeyboardMarkup(rows)


async def draw(bot, game: Game, fresh=False):
    """Send or edit the game message. Photo mode shows the live image; text mode is a pure rich message."""
    global ICONS_OK
    text, chat = game_text(game), game.chat_id
    for attempt in range(2):
        kb = game_keyboard(game)
        try:
            if IMAGE_MODE:
                png, game.pal = await asyncio.to_thread(board.render, game, LINKS, game.pal)
                if game.msg_id and not fresh and game.is_photo:
                    return await bot.edit_message_media(
                        chat_id=chat, message_id=game.msg_id, reply_markup=kb,
                        media=InputMediaPhoto(io.BytesIO(png), caption=rich.classic(text), parse_mode=ParseMode.HTML))
                msg = await bot.send_photo(chat, io.BytesIO(png), caption=rich.classic(text), parse_mode=ParseMode.HTML, reply_markup=kb)
                game.msg_id, game.is_photo = msg.message_id, True
                return msg
            if game.msg_id and not fresh and not game.is_photo:
                return await bot.edit_message_text(text, chat_id=chat, message_id=game.msg_id, parse_mode=ParseMode.HTML, reply_markup=kb)
            msg = await bot.send_message(chat, text, parse_mode=ParseMode.HTML, reply_markup=kb)
            game.msg_id, game.is_photo = msg.message_id, False
            return msg
        except BadRequest as err:
            low = str(err).lower()
            if "not modified" in low:
                return None
            if attempt == 0 and ICONS_OK and ("emoji" in low or "icon" in low or "button" in low):
                ICONS_OK = False          # the bot owner has no Premium: use plain buttons from now on
                log.warning("Button icons refused, switching them off: %s", err)
                continue
            if attempt == 0 and game.msg_id and not fresh:
                fresh = True              # old message was deleted: post a new one
                continue
            raise


async def move_by_bot(bot, game: Game):
    await asyncio.sleep(0.6)
    game.play(bot_move(game.board, game.level), "O")
    STATS.record(game)
    await draw(bot, game)


def lock_for(chat_id):
    return LOCKS.setdefault(chat_id, asyncio.Lock())


def can_replace(game, uid):
    return game is None or game.over or game.stale or uid == OWNER_ID


def forget(game):
    for s in "XO":
        SESSIONS.pop(game.p[s]["id"], None)
    GAMES.pop(game.chat_id, None)


async def open_game(bot, chat_id, user, level=None):
    old = GAMES.get(chat_id)
    if not can_replace(old, user.id):
        if old.symbol_of(user.id):
            return "You already have a game here. Use /newgame to restart or /endgame to close it."
        return "A game is running in this chat. Tap Join if it is open, or wait for it to finish."
    if old:
        forget(old)
    game = Game(chat_id, user.id, clean_name(user, "Player 1"))
    if level:
        game.p["O"].update(id=BOT_ID, name="Axiom Bot")
        game.level = level
    GAMES[chat_id] = game
    SESSIONS[user.id] = chat_id
    await draw(bot, game, fresh=True)
    return None


# ---------------------------------------------------------------- info screens
def start_screen():
    text = (f"\U0001F3AE <b>Axiom Tic-Tac-Toe</b>\n<i>The classic game, live inside Telegram</i>\n\n"
            "<blockquote>\U0001F525 <b>Live board image</b> that updates every move\n"
            "\u26A1 <b>Colour buttons</b>: red is X, green is O\n"
            "\U0001F9E0 <b>Play the bot</b> when nobody is around\n"
            "\U0001F451 Works in groups and in private chat</blockquote>\n\n"
            "<b>3 easy steps</b>\n1. Add me to a group\n2. Send /newttt\n3. A friend taps <b>Join</b>")
    rows = [[btn("Play vs Bot", "bot:hard", "\U0001F3AE", "success"), btn("Add to Group", style="primary", icon="\U0001F195",
                                                                         url=f"https://t.me/{LINKS['bot']}?startgroup=true")],
            [btn("Help", "help", "\U0001F4A1", "primary")]]
    if LINKS["owner"]:
        rows[-1].insert(0, btn("Owner", icon="\U0001F451", style="danger", url=LINKS["owner"]))
    extra = [btn(n, icon=i, style="primary", url=LINKS[k]) for k, n, i in (("channel", "Support Channel", "\U0001F514"), ("group", "Support Group", "\U0001F4AC")) if LINKS[k]]
    if extra:
        rows.append(extra)
    return text, InlineKeyboardMarkup(rows)


HELP = {
    "game": ("\U0001F3AE <b>Game commands</b>", [("/newttt", "start a new game"), ("/join", "join as Player 2 (O)"),
             ("/bot", "play against the bot"), ("/mygame", "see your current game")]),
    "manage": ("\u2699 <b>Manage commands</b>", [("/newgame", "restart with the same players"),
               ("/endgame", "close the current game")]),
    "stats": ("\U0001F4CC <b>Stats and info</b>", [("/stats", "your wins, losses, draws"), ("/top", "leaderboard"),
              ("/start", "welcome screen"), ("/help", "this menu")]),
}


def help_screen(key=None):
    if key in HELP:
        title, items = HELP[key]
        text = title + "\n\n" + "\n".join(f"<b>{c}</b> - {d}" for c, d in items)
    else:
        text = "\U0001F4A1 <b>Help</b>\n\nPick a topic to see its commands.\n\n<blockquote>Red buttons are X. Green buttons are O.\nBlue buttons are empty cells.</blockquote>"
    rows = [[btn("Game", "help:game", "\U0001F3AE", "success"), btn("Manage", "help:manage", "\u2699", "primary")],
            [btn("Stats", "help:stats", "\U0001F4CC", "primary"), btn("Back", "start", None, "danger")]]
    return text, InlineKeyboardMarkup(rows)


def stats_text(uid, name):
    r = STATS.of(uid)
    total = r["w"] + r["l"] + r["d"]
    rate = f"{r['w'] * 100 / total:.0f}%" if total else "-"
    return (f"\U0001F4CC <b>Stats for {esc(name)}</b>\n\n"
            f"<table bordered><tr><th>Wins</th><th>Losses</th><th>Draws</th><th>Win rate</th></tr>"
            f"<tr><td>{r['w']}</td><td>{r['l']}</td><td>{r['d']}</td><td>{rate}</td></tr></table>")


# ---------------------------------------------------------------- commands
async def say(update: Update, text, markup=None):
    await update.effective_message.reply_text(text, parse_mode=ParseMode.HTML, reply_markup=markup)


async def cmd_start(update, ctx):
    text, kb = start_screen()
    await say(update, text, kb)


async def cmd_help(update, ctx):
    text, kb = help_screen()
    await say(update, text, kb)


async def cmd_new(update, ctx, level=None):
    msg = await open_game(ctx.bot, update.effective_chat.id, update.effective_user, level)
    if msg:
        await say(update, "\u26D4 " + msg)
    else:
        try:
            await update.effective_message.delete()
        except Exception:
            pass


async def cmd_bot(update, ctx):
    await cmd_new(update, ctx, "hard")


async def join(bot, chat_id, user):
    game = GAMES.get(chat_id)
    if not game or game.over:
        return "No open game here. Use /newttt."
    if game.ready:
        return "This game is already full."
    if user.id == game.p["X"]["id"]:
        return "You started this game. Wait for a friend."
    game.p["O"].update(id=user.id, name=clean_name(user, "Player 2"))
    SESSIONS[user.id] = chat_id
    game.touch()
    await draw(bot, game)
    return None


async def cmd_join(update, ctx):
    async with lock_for(update.effective_chat.id):
        err = await join(ctx.bot, update.effective_chat.id, update.effective_user)
    if err:
        await say(update, "\u26D4 " + err)


async def cmd_newgame(update, ctx):
    game = GAMES.get(update.effective_chat.id)
    if not game:
        return await say(update, "No active game. Use /newttt.")
    if not game.symbol_of(update.effective_user.id) and not game.stale:
        return await say(update, "\u26D4 You are not part of this game.")
    async with lock_for(game.chat_id):
        game.reset()
        await draw(ctx.bot, game, fresh=True)


async def cmd_endgame(update, ctx):
    game = GAMES.get(update.effective_chat.id)
    if not game:
        return await say(update, "No active game to end. Use /newttt.")
    uid = update.effective_user.id
    if not (game.symbol_of(uid) or game.stale or uid == OWNER_ID):
        return await say(update, "\u26D4 Only the players can end this game.")
    forget(game)
    await say(update, "\U0001F480 <b>Game ended.</b>\nUse /newttt to start a new one.")


async def cmd_mygame(update, ctx):
    cid = SESSIONS.get(update.effective_user.id)
    game = GAMES.get(cid) if cid else None
    if not game:
        return await say(update, "You have no active game. Use /newttt.")
    await say(update, game_text(game))


async def cmd_stats(update, ctx):
    await say(update, stats_text(update.effective_user.id, update.effective_user.first_name))


async def cmd_top(update, ctx):
    rows = "".join(f"<tr><td>{i}</td><td>{mention(r.get('id'), r['name'] or '-')}</td><td>{r['w']}</td></tr>" for i, r in enumerate(STATS.top(), 1))
    if not rows:
        return await say(update, "\U0001F4CC <b>Leaderboard</b>\n\nNo games finished yet.")
    await say(update, f"\U0001F4CC <b>Top players</b>\n\n<table bordered striped><tr><th>#</th><th>Player</th><th>Wins</th></tr>{rows}</table>")


# ---------------------------------------------------------------- buttons
async def on_button(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    q = update.callback_query
    data, user, msg = q.data, q.from_user, q.message
    chat_id = msg.chat.id

    if data == "start":
        text, kb = start_screen()
        return await _page(q, text, kb)
    if data == "help" or data.startswith("help:"):
        text, kb = help_screen(data.partition(":")[2])
        return await _page(q, text, kb)
    if data == "status":
        return await q.answer("Just play your turn!")
    if data == "stats":
        r = STATS.of(user.id)
        return await q.answer(f"{user.first_name}: {r['w']} wins, {r['l']} losses, {r['d']} draws", show_alert=True)

    if data.startswith("bot:"):
        if msg.message_id == (GAMES.get(chat_id).msg_id if GAMES.get(chat_id) else None):
            game = GAMES[chat_id]                      # tapped on the waiting game: the starter or any player
            if game.ready:
                return await q.answer("This game is already full.", show_alert=True)
            if user.id != game.p["X"]["id"]:
                return await q.answer("Only the player who started the game can add the bot.", show_alert=True)
            async with lock_for(chat_id):
                game.p["O"].update(id=BOT_ID, name="Axiom Bot")
                game.level = data[4:]
                game.touch()
                await draw(ctx.bot, game)
            return await q.answer("The bot joined!")
        await q.answer()
        err = await open_game(ctx.bot, chat_id, user, data[4:])
        if err:
            await ctx.bot.send_message(chat_id, "\u26D4 " + err)
        return

    game = GAMES.get(chat_id)
    if not game or msg.message_id != game.msg_id:
        return await q.answer("This game is finished or too old. Use /newttt.", show_alert=True)

    async with lock_for(chat_id):
        if data == "join":
            err = await join(ctx.bot, chat_id, user)
            return await q.answer(err or "You joined as Player 2 (O)!", show_alert=bool(err))
        if data == "end":
            if not (game.symbol_of(user.id) or game.stale or user.id == OWNER_ID):
                return await q.answer("Only the players can end this game.", show_alert=True)
            forget(game)
            await _page(q, "\U0001F480 <b>Game ended.</b>\nUse /newttt to start a new one.", None)
            return await q.answer()
        if data == "again":
            if not game.symbol_of(user.id):
                return await q.answer("This is not your game.", show_alert=True)
            game.reset()
            await draw(ctx.bot, game)
            return await q.answer("New round!")
        if data.startswith("c:"):
            if game.over:
                return await q.answer("The game is over. Tap Play Again.", show_alert=True)
            if not game.ready:
                return await q.answer("Waiting for Player 2. Tap Join.", show_alert=True)
            cur = game.p[game.turn]
            if user.id != cur["id"]:
                msg_text = f"It's {cur['name']}'s turn!" if game.symbol_of(user.id) else "You are not part of this game."
                return await q.answer(msg_text, show_alert=True)
            cell = int(data[2:])
            if not game.play(cell, game.turn):
                return await q.answer("That cell is already taken!", show_alert=True)
            STATS.record(game)
            await draw(ctx.bot, game)
            await q.answer()
            if game.bot_turn():
                await move_by_bot(ctx.bot, game)


async def _page(q, text, kb):
    """Edit the message under the button, whether it is a rich message or a photo caption."""
    if q.message.photo:
        await q.message.edit_caption(rich.classic(text), parse_mode=ParseMode.HTML, reply_markup=kb)
    else:
        await q.edit_message_text(text, parse_mode=ParseMode.HTML, reply_markup=kb)
    try:
        await q.answer()
    except Exception:
        pass


async def on_error(update, ctx):
    log.error("Update caused an error", exc_info=ctx.error)
    try:
        if isinstance(update, Update) and update.callback_query:
            await update.callback_query.answer("Something went wrong. Please try again.", show_alert=True)
    except Exception:
        pass


# ---------------------------------------------------------------- startup
async def post_init(app: Application):
    LINKS["bot"] = app.bot.username
    LINKS["channel"], LINKS["group"] = link(os.getenv("SUPPORT_CHANNEL")), link(os.getenv("SUPPORT_GROUP"))
    LINKS["owner"] = link(OWNER_USERNAME)
    if not LINKS["owner"] and OWNER_ID:
        try:
            chat = await app.bot.get_chat(OWNER_ID)
            LINKS["owner"] = link(chat.username)
        except Exception:
            log.warning("Owner button hidden: set OWNER_USERNAME, or make the owner press /start and restart.")
    await app.bot.set_my_commands([BotCommand(c, d) for c, d in [
        ("start", "Welcome screen"), ("newttt", "Start a new game"), ("join", "Join as Player 2"), ("bot", "Play against the bot"),
        ("newgame", "Restart the game"), ("endgame", "End the game"), ("mygame", "My current game"),
        ("stats", "My stats"), ("top", "Leaderboard"), ("help", "Help and commands")]])


def health_server():
    port = os.getenv("PORT")
    if not port:
        return

    class OK(BaseHTTPRequestHandler):
        def do_GET(self):
            self.send_response(200)
            self.end_headers()
            self.wfile.write(b"OK")

        def log_message(self, *a):
            pass

    threading.Thread(target=HTTPServer(("0.0.0.0", int(port)), OK).serve_forever, daemon=True).start()


def main():
    if not TOKEN:
        raise SystemExit("Set TELEGRAM_BOT_TOKEN in your environment.")
    health_server()
    app = Application.builder().bot(rich.RichBot(TOKEN)).post_init(post_init).build()
    for name, fn in (("start", cmd_start), ("help", cmd_help), ("newttt", cmd_new), ("join", cmd_join), ("bot", cmd_bot),
                     ("newgame", cmd_newgame), ("endgame", cmd_endgame), ("mygame", cmd_mygame), ("stats", cmd_stats),
                     ("top", cmd_top)):
        app.add_handler(CommandHandler(name, fn))
    app.add_handler(CallbackQueryHandler(on_button))
    app.add_error_handler(on_error)
    log.info("Tic-Tac-Toe bot started")
    app.run_polling(drop_pending_updates=True)


if __name__ == "__main__":
    main()

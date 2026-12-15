# Axiom Tic-Tac-Toe Bot
Tic-Tac-Toe for Telegram with a **live board image**, **colour buttons** (red = X, green = O), **premium emoji** and a **bot opponent**. Works in groups and in private chat. Built on the latest Telegram Bot API (rich messages).

## Setup
1. Create a bot in @BotFather. The account that owns the bot needs *Telegram Premium* for premium emoji.
2. Copy `.env.example` to `.env` and fill it.
3. `pip install -r requirements.txt` then `python tictactoe_bot.py`

## Hosting
- **Heroku:** deploy, set the config vars, then turn the `worker` dyno on.
- **VPS, Railway, Render, Koyeb:** run `python tictactoe_bot.py`. If the host needs a web port, it is opened automatically from `PORT`.
- Run only **one** copy of the bot.

## Commands
`/start` `/help` `/newttt` `/join` `/bot` `/newgame` `/endgame` `/mygame` `/stats` `/top`

## Notes
- No API ID or API hash is needed any more.
- Stats are saved in `stats.json`. On Heroku this file is wiped on restart.
- Never commit your `.env` file.

## Image fonts
The live image uses the fonts in `fonts/` (Latin, Hindi and most other scripts, stylish names). To add another script, drop its `.ttf`/`.otf` file into `fonts/`.

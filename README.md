# ProShunya

A paper-trading platform for testing OTOCO orders on US stocks. It replays the rules on past
prices and can run them on an Alpaca paper account. It has no way to trade real money: the
paper address is fixed in the code.

## Start the app

You need [Docker](https://docs.docker.com/get-docker/).

```sh
cp .env.example .env    # first time only; set POSTGRES_PASSWORD before the first start
docker compose up --build
```

Open <http://localhost:8000> and create the account. Only one account can exist.

To try the app without real data, open **Prices**, choose **Load made-up prices**, then run a
backtest. Those prices are random and say nothing about real trading.

## Use real prices

Create a free [Alpaca paper account](https://docs.alpaca.markets/us/docs/paper-trading), put its
keys in `.env` and restart. Then:

1. **Pre-market lists:** enter each day's symbols, or import a CSV with `date,symbol`.
2. **Prices:** download the minutes after each open, or import a CSV with
   `symbol,time,open,high,low,close,volume`. Times without an offset are New York time.
3. **Backtests:** choose the dates and run.

This repository is public. Keep keys in `.env`, which git ignores.

## Trade on paper

With the keys in place, enter the day's list before 09:30 New York time and choose **Start** on
the **Paper trading** page. Keep the computer and Docker running until the day's trades are closed.

A sleeping computer cannot cancel or sell anything. On a Mac, keep it plugged in with the lid open
and start the app with `caffeinate -i docker compose up --build`.

- **Stop** cancels waiting buy orders and blocks new ones. Shares already bought keep their sell
  orders.
- **Stop and sell everything** also sells open positions at the market price.
- The profit target and maximum loss are held by Alpaca, so they still work if this app stops.
  The break-even and longest-hold exits need the app.
- Nothing is bought on market holidays, or if the computer's clock is more than 5 seconds wrong.
- Use a paper account only for this app. Symbols it already holds are skipped.

Live results will differ from backtests. A paper order pays at most the trigger price plus the
estimated cost, so it can miss a fast rise that a backtest counts as bought.

## Rank the list with AI

This step is optional. Put a [Claude API key](https://platform.claude.com/) in `.env` as
`ANTHROPIC_API_KEY` and restart. Usage is billed to that key, with at most three requests a day.

On days when paper trading is on, Claude scores the list between 09:15 and 09:26 New York time.
It is sent the symbols, your trading rules, recent prices and news headlines. The list needs at
least two symbols.

The scores do not change any order. Every symbol is traded by the same rules, and the
**AI ranking** page compares the AI's picks with the rest. An answer that is late, incomplete or
does not score every symbol once is recorded and not used.

## The rules

| Step | Rule | Default |
| --- | --- | --- |
| Buy | Price rises above the opening price within the first minute, or the order is cancelled | $0.05 |
| Take profit | Sell at this gain per share | $0.51 |
| Break-even | After this wait, sell once the entry price is available | 5 minutes |
| Maximum loss | Sell when the price falls this far below entry | $0.50 |
| Longest hold | Sell at any price | 30 minutes |
| Position size | Largest share of the portfolio in one symbol | 10% |
| Daily loss | Planned losses of the day's orders added together | 2% |
| AI picks | How many of the best-scored symbols are compared with the rest | 3 |
| Cost | Taken from each fill that is not a limit order | $0.02 per share |

The one-minute window and the $0.51 target come from the example site. The other defaults are
assumptions, and all except the one-minute window can be changed on the **Rules** page.

One-minute prices do not show the order of events inside a minute. When a bar reaches both the
maximum loss and a profit exit, the backtest counts the loss.

## Develop

```sh
docker run -d --name proshunya-dev -p 127.0.0.1:5432:5432 -e POSTGRES_USER=proshunya \
  -e POSTGRES_PASSWORD=proshunya -e POSTGRES_DB=proshunya postgres:17-alpine
docker exec proshunya-dev createdb -U proshunya proshunya_test

cd backend
uv sync
uv run pytest
uv run alembic upgrade head
uv run uvicorn app.main:app --reload
uv run python -m app.trader    # only for paper trading, in its own terminal

cd frontend        # in a second terminal
npm ci
npm run dev
```

## Next

A paper trial of at least eight weeks, comparing the AI's picks with the rest of the list.

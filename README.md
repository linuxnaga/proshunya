# ProShunya

A paper-trading platform for testing OTOCO orders on US stocks. This version replays the
rules on past prices. It does not send orders and has no way to trade real money.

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

cd frontend        # in a second terminal
npm ci
npm run dev
```

## Next

Paper orders through Alpaca with a stop button, then AI ranking of the pre-market list, then a
side-by-side paper trial.

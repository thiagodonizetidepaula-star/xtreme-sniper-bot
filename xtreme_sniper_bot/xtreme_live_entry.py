import os
import time
import logging
from datetime import datetime

import requests
from dotenv import load_dotenv
from iqoptionapi.stable_api import IQ_Option

load_dotenv()

IQ_EMAIL = os.getenv("IQ_EMAIL", "").strip()
IQ_PASS = os.getenv("IQ_PASS", "").strip()

TELEGRAM_BOT_TOKEN = os.getenv("TELEGRAM_BOT_TOKEN", "").strip()
TELEGRAM_CHAT_ID = os.getenv("TELEGRAM_CHAT_ID", "").strip()

ACCOUNT_TYPE = os.getenv("ACCOUNT_TYPE", "PRACTICE").strip().upper()

# FIXO COMO VOCÊ PEDIU
AMOUNT = 5.0
EXPIRATION = 1
MAX_ENTRIES = 10

SCAN_INTERVAL = float(os.getenv("SCAN_INTERVAL", "1.0"))

# Xtreme Sniper original
MA_FAST = int(os.getenv("MA_FAST", "1"))
MA_SLOW = int(os.getenv("MA_SLOW", "34"))
SIGNAL_PERIOD = int(os.getenv("SIGNAL_PERIOD", "5"))

# filtro de tendência
USE_TREND_FILTER = os.getenv("USE_TREND_FILTER", "1").strip() == "1"
TREND_LOOKBACK = int(os.getenv("TREND_LOOKBACK", "60"))

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s | %(levelname)s | %(message)s"
)

iq = None
valid_assets = []

wins = 0
losses = 0
dojis = 0
rejected = 0
entries = 0
unconfirmed = 0

# CONTROLE ANTI-DUPLICAÇÃO
processed_signals = set()
last_entry_minute = None
trade_in_progress = False


def telegram(msg):
    if not TELEGRAM_BOT_TOKEN or not TELEGRAM_CHAT_ID:
        return

    url = f"https://api.telegram.org/bot{TELEGRAM_BOT_TOKEN}/sendMessage"

    try:
        requests.post(
            url,
            json={
                "chat_id": TELEGRAM_CHAT_ID,
                "text": msg
            },
            timeout=15
        )
    except Exception as e:
        logging.error(f"Erro Telegram: {e}")


def get_balance_safe():
    try:
        balance = iq.get_balance()
        return float(balance)
    except Exception:
        return 0.0


def balance_text():
    banca = get_balance_safe()
    return f"?? Banca atual: {banca:.2f}"


def accuracy():
    total = wins + losses
    if total <= 0:
        return 0.0
    return round((wins / total) * 100, 1)


def placar():
    return (
        f"?? Placar atual\n"
        f"? Vitórias: {wins}\n"
        f"? Derrotas: {losses}\n"
        f"? Doji: {dojis}\n"
        f"?? Recusadas: {rejected}\n"
        f"?? Não confirmadas: {unconfirmed}\n"
        f"?? Assertividade: {accuracy()}%\n"
        f"?? Entradas aceitas: {entries}/{MAX_ENTRIES}\n"
        f"{balance_text()}"
    )


def connect():
    global iq

    iq = IQ_Option(IQ_EMAIL, IQ_PASS)
    status, reason = iq.connect()

    if not status:
        print("Erro conexão:", reason)
        raise SystemExit

    iq.change_balance(ACCOUNT_TYPE)
    print("Conectado com sucesso")


def ensure_connection():
    global iq

    try:
        if iq and iq.check_connect():
            return True
    except Exception:
        pass

    logging.warning("Reconectando...")
    try:
        status, reason = iq.connect()
        if status:
            iq.change_balance(ACCOUNT_TYPE)
            return True
        logging.error(f"Falha reconexão: {reason}")
    except Exception as e:
        logging.error(f"Erro reconexão: {e}")

    return False


def validate_assets():
    global valid_assets

    open_assets = iq.get_all_open_time()

    melhores = [
        "EURUSD",
        "GBPUSD",
        "USDJPY",
        "AUDUSD",
        "EURJPY",
        "EURGBP",
        "USDCHF",
        "NZDUSD",
        "GBPJPY",
        "AUDJPY"
    ]

    encontrados = []

    for market in ["turbo", "binary"]:
        if market not in open_assets:
            continue

        for asset, info in open_assets[market].items():
            if info.get("open"):
                base = asset.replace("-OTC", "")
                if base in melhores and asset not in encontrados:
                    encontrados.append(asset)

    valid_assets = encontrados

    print("Ativos encontrados:")
    print(valid_assets)

    if not valid_assets:
        raise SystemExit("Nenhum ativo válido encontrado.")


def sma(values, period):
    if len(values) < period:
        return []

    out = []
    for i in range(period - 1, len(values)):
        out.append(sum(values[i - period + 1:i + 1]) / period)
    return out


def wma(values, period):
    if len(values) < period:
        return []

    weights = list(range(1, period + 1))
    total_weight = sum(weights)
    out = []

    for i in range(period - 1, len(values)):
        chunk = values[i - period + 1:i + 1]
        val = sum(v * w for v, w in zip(chunk, weights)) / total_weight
        out.append(val)

    return out


def trend_score(closes):
    if len(closes) < max(80, TREND_LOOKBACK):
        return 0.0

    sma_now = sum(closes[-34:]) / 34
    sma_prev = sum(closes[-54:-20]) / 34
    slope = sma_now - sma_prev

    pct = (closes[-1] - closes[-TREND_LOOKBACK]) / max(1e-9, closes[-TREND_LOOKBACK])

    return abs(slope) + abs(pct)


def is_trending(closes):
    if len(closes) < max(80, TREND_LOOKBACK):
        return False
    return trend_score(closes) > 0.0001


def xtreme_sniper_signal_from_candles(candles):
    if not candles or len(candles) < (MA_SLOW + SIGNAL_PERIOD + 10):
        return None

    candles = sorted(candles, key=lambda x: x["from"])
    closes = [float(c["close"]) for c in candles]

    sma_fast_series = sma(closes, MA_FAST)
    sma_slow_series = sma(closes, MA_SLOW)

    if not sma_fast_series or not sma_slow_series:
        return None

    min_len = min(len(sma_fast_series), len(sma_slow_series))
    sma_fast_series = sma_fast_series[-min_len:]
    sma_slow_series = sma_slow_series[-min_len:]

    buffer1 = [f - s for f, s in zip(sma_fast_series, sma_slow_series)]
    buffer2 = wma(buffer1, SIGNAL_PERIOD)

    if len(buffer2) < 2:
        return None

    aligned_buffer1 = buffer1[-len(buffer2):]

    b1_now = aligned_buffer1[-1]
    b1_prev = aligned_buffer1[-2]
    b2_now = buffer2[-1]
    b2_prev = buffer2[-2]

    buy = (b1_now > b2_now) and (b1_prev < b2_prev)
    sell = (b1_now < b2_now) and (b1_prev > b2_prev)

    last_closed = candles[-1]

    if buy:
        return {
            "direction": "call",
            "time": int(last_closed["from"]),
            "buffer1_now": round(b1_now, 8),
            "buffer2_now": round(b2_now, 8)
        }

    if sell:
        return {
            "direction": "put",
            "time": int(last_closed["from"]),
            "buffer1_now": round(b1_now, 8),
            "buffer2_now": round(b2_now, 8)
        }

    return None


def detect_signal(asset):
    try:
        candles = iq.get_candles(asset, 60, 120, time.time())
    except Exception as e:
        logging.error(f"Erro candles {asset}: {e}")
        return None

    if not candles or len(candles) < 60:
        return None

    candles = sorted(candles, key=lambda x: x["from"])
    closes = [float(x["close"]) for x in candles]

    if USE_TREND_FILTER and not is_trending(closes):
        return None

    sig = xtreme_sniper_signal_from_candles(candles)
    if not sig:
        return None

    return {
        "asset": asset,
        "direction": sig["direction"],
        "strategy": f"Xtreme Sniper original ({MA_FAST}/{MA_SLOW}/{SIGNAL_PERIOD})",
        "time": sig["time"],
        "buffer1_now": sig["buffer1_now"],
        "buffer2_now": sig["buffer2_now"]
    }


def send_start_message():
    telegram(
        f"?? Xtreme Sniper iniciado\n"
        f"?? Conta: {ACCOUNT_TYPE}\n"
        f"?? Valor por entrada: {AMOUNT}\n"
        f"? Expiração: {EXPIRATION}m\n"
        f"?? Máximo de operações: {MAX_ENTRIES}\n"
        f"?? Ativos monitorados: {', '.join(valid_assets)}\n"
        f"?? Estratégia: Xtreme Sniper original\n"
        f"?? Parâmetros: MA_FAST={MA_FAST} | MA_SLOW={MA_SLOW} | SIGNAL={SIGNAL_PERIOD}\n"
        f"?? Filtro tendência: {'ON' if USE_TREND_FILTER else 'OFF'}\n"
        f"{balance_text()}"
    )


def send_signal_message(signal):
    lado = "COMPRA" if signal["direction"] == "call" else "VENDA"
    emoji = "??" if signal["direction"] == "call" else "??"

    telegram(
        f"?? SINAL ENCONTRADO\n"
        f"{emoji} {lado}\n"
        f"?? Ativo: {signal['asset']}\n"
        f"?? Valor: {AMOUNT}\n"
        f"? Expiração: {EXPIRATION}m\n"
        f"?? Estratégia: {signal['strategy']}\n"
        f"?? buffer1: {signal['buffer1_now']}\n"
        f"?? buffer2: {signal['buffer2_now']}\n"
        f"?? Seta confirmada no candle: {datetime.fromtimestamp(signal['time']).strftime('%d/%m/%Y %H:%M:%S')}\n"
        f"?? Entrada: próxima vela\n\n"
        f"{placar()}"
    )


def send_order_message(asset, direction, order_id, entry_candle_time):
    lado = "COMPRA" if direction == "call" else "VENDA"
    emoji = "??" if direction == "call" else "??"

    telegram(
        f"?? ORDEM ENVIADA\n"
        f"{emoji} {lado}\n"
        f"?? Ativo: {asset}\n"
        f"?? Valor: {AMOUNT}\n"
        f"? Expiração: {EXPIRATION}m\n"
        f"?? ID: {order_id}\n"
        f"?? Entrada na vela: {datetime.fromtimestamp(entry_candle_time).strftime('%d/%m/%Y %H:%M:%S')}\n"
        f"{balance_text()}\n"
        f"?? Entradas aceitas: {entries}/{MAX_ENTRIES}"
    )


def send_rejected_message(asset, direction, reason):
    lado = "COMPRA" if direction == "call" else "VENDA"
    emoji = "??" if direction == "call" else "??"

    telegram(
        f"?? ORDEM RECUSADA\n"
        f"{emoji} {lado}\n"
        f"?? Ativo: {asset}\n"
        f"?? Valor: {AMOUNT}\n"
        f"Motivo: {reason}\n"
        f"{balance_text()}\n"
        f"?? Entradas aceitas continuam: {entries}/{MAX_ENTRIES}"
    )


def send_win_message(asset, direction, order_id, result, source):
    lado = "COMPRA" if direction == "call" else "VENDA"
    emoji = "??" if direction == "call" else "??"

    telegram(
        f"? WIN\n"
        f"{emoji} {lado}\n"
        f"?? Ativo: {asset}\n"
        f"?? ID: {order_id}\n"
        f"?? Resultado: {result:.2f}\n"
        f"?? Confirmação: {source}\n\n"
        f"{placar()}"
    )


def send_loss_message(asset, direction, order_id, result, source):
    lado = "COMPRA" if direction == "call" else "VENDA"
    emoji = "??" if direction == "call" else "??"

    telegram(
        f"? LOSS\n"
        f"{emoji} {lado}\n"
        f"?? Ativo: {asset}\n"
        f"?? ID: {order_id}\n"
        f"?? Resultado: {result:.2f}\n"
        f"?? Confirmação: {source}\n\n"
        f"{placar()}"
    )


def send_doji_message(asset, direction, order_id, source):
    lado = "COMPRA" if direction == "call" else "VENDA"
    emoji = "??" if direction == "call" else "??"

    telegram(
        f"? DOJI / EMPATE\n"
        f"{emoji} {lado}\n"
        f"?? Ativo: {asset}\n"
        f"?? ID: {order_id}\n"
        f"?? Confirmação: {source}\n\n"
        f"{placar()}"
    )


def send_unconfirmed_message(asset, direction, order_id):
    lado = "COMPRA" if direction == "call" else "VENDA"
    emoji = "??" if direction == "call" else "??"

    telegram(
        f"?? RESULTADO NÃO CONFIRMADO\n"
        f"{emoji} {lado}\n"
        f"?? Ativo: {asset}\n"
        f"?? ID: {order_id}\n"
        f"Motivo: não foi possível consultar o resultado da operação.\n\n"
        f"{placar()}"
    )


def wait_next_candle():
    now = time.time()
    wait = 60 - (int(now) % 60)
    if wait < 1:
        wait = 1
    time.sleep(wait + 0.2)


def get_entry_candle_time():
    now = int(time.time())
    return now - (now % 60)


def check_result_broker(order_id):
    wait_time = (EXPIRATION * 60) + 8
    time.sleep(wait_time)

    for _ in range(15):
        try:
            ensure_connection()
            result = iq.check_win_v4(order_id)

            if result is None:
                time.sleep(2)
                continue

            try:
                return float(result)
            except Exception:
                time.sleep(2)
                continue

        except Exception as e:
            logging.error(f"Erro ao consultar resultado broker {order_id}: {e}")
            time.sleep(2)

    return None


def check_result_candle_fallback(asset, direction, entry_candle_time):
    try:
        ensure_connection()
        time.sleep(3)

        candles = iq.get_candles(asset, 60, EXPIRATION + 5, time.time())
        candles = sorted(candles, key=lambda x: x["from"])

        target = None
        for c in candles:
            if int(c["from"]) == int(entry_candle_time):
                target = c
                break

        if target is None:
            return None

        o = float(target["open"])
        cl = float(target["close"])

        if abs(cl - o) < 1e-10:
            return {"status": "doji"}

        if direction == "call":
            return {"status": "win"} if cl > o else {"status": "loss"}

        if direction == "put":
            return {"status": "win"} if cl < o else {"status": "loss"}

        return None

    except Exception as e:
        logging.error(f"Erro fallback candle {asset}: {e}")
        return None


def execute(signal):
    global entries, wins, losses, dojis, rejected, unconfirmed
    global trade_in_progress, last_entry_minute

    asset = signal["asset"]
    direction = signal["direction"]

    if trade_in_progress:
        logging.info("Operação já em andamento. Ignorando novo sinal.")
        return

    trade_in_progress = True

    try:
        send_signal_message(signal)

        wait_next_candle()
        ensure_connection()

        entry_candle_time = get_entry_candle_time()
        current_minute = int(entry_candle_time // 60)

        if last_entry_minute == current_minute:
            logging.info("Entrada já realizada neste minuto. Bloqueando duplicação.")
            return

        try:
            status, order_id = iq.buy(AMOUNT, asset, direction, EXPIRATION)
        except Exception as e:
            rejected += 1
            send_rejected_message(asset, direction, str(e))
            return

        if not status or not order_id:
            rejected += 1
            send_rejected_message(asset, direction, str(order_id))
            return

        entries += 1
        last_entry_minute = current_minute

        send_order_message(asset, direction, order_id, entry_candle_time)

        broker_result = check_result_broker(order_id)

        if broker_result is not None:
            if broker_result > 0:
                wins += 1
                send_win_message(asset, direction, order_id, broker_result, "broker")
                return
            elif broker_result < 0:
                losses += 1
                send_loss_message(asset, direction, order_id, broker_result, "broker")
                return
            else:
                dojis += 1
                send_doji_message(asset, direction, order_id, "broker")
                return

        fallback = check_result_candle_fallback(asset, direction, entry_candle_time)

        if fallback is None:
            unconfirmed += 1
            send_unconfirmed_message(asset, direction, order_id)
            return

        if fallback["status"] == "win":
            wins += 1
            send_win_message(asset, direction, order_id, 0.0, "vela")
            return

        if fallback["status"] == "loss":
            losses += 1
            send_loss_message(asset, direction, order_id, 0.0, "vela")
            return

        if fallback["status"] == "doji":
            dojis += 1
            send_doji_message(asset, direction, order_id, "vela")
            return

        unconfirmed += 1
        send_unconfirmed_message(asset, direction, order_id)

    finally:
        trade_in_progress = False


def run():
    global processed_signals

    connect()
    validate_assets()
    send_start_message()

    while True:
        try:
            ensure_connection()

            if entries >= MAX_ENTRIES:
                telegram(
                    f"?? Limite de entradas atingido\n\n"
                    f"{placar()}"
                )
                break

            for asset in valid_assets:
                if trade_in_progress:
                    break

                signal = detect_signal(asset)

                if not signal:
                    continue

                signal_key = f"{signal['asset']}_{signal['direction']}_{signal['time']}"

                if signal_key in processed_signals:
                    continue

                processed_signals.add(signal_key)

                # limpeza simples para não crescer infinito
                if len(processed_signals) > 500:
                    processed_signals = set(list(processed_signals)[-200:])

                execute(signal)
                break

            time.sleep(SCAN_INTERVAL)

        except KeyboardInterrupt:
            print("Encerrado manualmente.")
            break
        except Exception as e:
            logging.error(f"Erro no loop principal: {e}")
            time.sleep(3)


if __name__ == "__main__":
    run()

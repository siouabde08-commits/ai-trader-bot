#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
🤖 AI Trader Pro - v4.3.18 (BTC, ETH, BNB, XRP, SOL - 80% Capital)
================================================================================
✅ Trades only: BTC, ETH, BNB, XRP, SOL
✅ Uses only 80% of available balance per trade (reserve 20%)
✅ ATR‑based SL/TP with automatic fallback to fixed percentages
✅ Trailing stop & breakeven protection active
✅ Fixed confluence threshold = 0.05 (no adaptive adjustment)
✅ No two consecutive trades on the same coin
"""

import os, sys, fcntl, asyncio, logging, pickle
import numpy as np
import pandas as pd
import ccxt
import time
from datetime import datetime, timedelta
from dataclasses import dataclass, field
from typing import Dict, List, Optional, Tuple
from collections import deque
from sklearn.ensemble import RandomForestClassifier, GradientBoostingClassifier
from sklearn.preprocessing import StandardScaler

try:
    from telegram import Update
    from telegram.ext import Application, CommandHandler, ContextTypes, MessageHandler, filters
    TELEGRAM_AVAILABLE = True
except ImportError:
    TELEGRAM_AVAILABLE = False

LOCK_FILE = "/tmp/ai_trader.lock"
lock_fd = None

def check_single_instance():
    global lock_fd
    try:
        lock_fd = open(LOCK_FILE, 'w')
        fcntl.flock(lock_fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        lock_fd.write(str(os.getpid()))
        lock_fd.flush()
    except (IOError, OSError):
        print("❌ ERROR: Bot already running")
        sys.exit(1)
    import atexit
    def cleanup():
        try:
            fcntl.flock(lock_fd, fcntl.LOCK_UN)
            lock_fd.close()
            os.unlink(LOCK_FILE)
        except:
            pass
    atexit.register(cleanup)

if sys.platform == 'linux':
    check_single_instance()
else:
    print("⚠️ Singleton lock only works on Linux; no locking applied.")

from config import (
    BINANCE_API_KEY,
    BINANCE_SECRET_KEY,
    TELEGRAM_BOT_TOKEN,
    TELEGRAM_CHAT_ID,
    USE_TESTNET,
    DRY_RUN,
    RISK_PER_TRADE,
    MAX_OPEN_POSITIONS
)
print("✅ Loaded config.py")

os.environ['BINANCE_API_KEY'] = BINANCE_API_KEY
os.environ['BINANCE_SECRET_KEY'] = BINANCE_SECRET_KEY
os.environ['TELEGRAM_BOT_TOKEN'] = TELEGRAM_BOT_TOKEN
os.environ['TELEGRAM_CHAT_ID'] = TELEGRAM_CHAT_ID

# =============================================================================
# CONFIGURATION DATACLASS
# =============================================================================
@dataclass
class Config:
    TELEGRAM_BOT_TOKEN: str = TELEGRAM_BOT_TOKEN
    TELEGRAM_CHAT_ID: str = TELEGRAM_CHAT_ID
    BINANCE_API_KEY: str = BINANCE_API_KEY
    BINANCE_SECRET_KEY: str = BINANCE_SECRET_KEY
    USE_TESTNET: bool = USE_TESTNET
    DRY_RUN: bool = DRY_RUN
    INITIAL_CAPITAL: float = 100.0
    RISK_PER_TRADE: float = RISK_PER_TRADE
    RETRAIN_INTERVAL_HOURS: int = 4
    MEMORY_SIZE: int = 500
    AUTO_OPTIMIZE_INTERVAL: int = 24
    ADAPTIVE_THRESHOLD: bool = True
    MIN_WIN_RATE_FOR_ADAPTATION: float = 0.35
    TIMEFRAMES: List[str] = field(default_factory=lambda: ["1m","3m","5m","15m","30m","1h","1d"])
    TRAIN_TIMEFRAMES: List[str] = field(default_factory=lambda: ["15m","1h"])
    ANALYSIS_TIMEFRAMES: List[str] = field(default_factory=lambda: ["1m","3m","5m","15m","30m","1h"])
    MAX_COINS: int = 5
    MIN_NOTIONAL: float = 10.0
    MAX_DRAWDOWN: float = 0.30
    TRAILING_STOP: bool = True
    TRAILING_ACTIVATION: float = 1.0
    TRAILING_PROTECTION_START: float = 0.80
    TRAILING_PROTECTION_END: float = 0.90
    BREAKEVEN_ACTIVATION: float = 0.5
    MIN_VOLUME: float = 10_000_000
    ALT_MIN_PRICE: float = 1.0
    PRICE_ACTION_WEIGHT: float = 0.5
    ML_WEIGHT: float = 0.5
    CONFLUENCE_THRESHOLD: float = 0.05
    RSI_PERIOD: int = 14
    MACD_FAST: int = 12
    MACD_SLOW: int = 26
    MACD_SIGNAL: int = 9
    SMA_FAST: int = 9
    SMA_SLOW: int = 21
    ATR_PERIOD: int = 14
    MAX_OPEN_POSITIONS: int = MAX_OPEN_POSITIONS
    USE_TREND_FILTER: bool = True
    ATR_MIN_FACTOR: float = 0.005
    ATR_MAX_FACTOR: float = 0.05
    COOLDOWN_MINUTES: int = 5
    AUTO_EXPORT_TRADES_INTERVAL: int = 50
    DATA_DIR: str = "data"
    MODELS_DIR: str = "models"
    LOGS_DIR: str = "logs"
    MEMORY_FILE: str = "memory/trade_memory.pkl"
    TRAILING_UPDATE_INTERVAL: int = 20
    SAFETY_MONITOR_INTERVAL: int = 10
    SL_PERCENT: float = 0.015
    TP_PERCENT: float = 0.03
    USE_ATR_SLTP: bool = True
    ATR_SL_MULTIPLIER: float = 1.5
    ATR_TP_MULTIPLIER: float = 3.0
    ATR_TIMEFRAME: str = "15m"
    CAPITAL_USAGE_RATIO: float = 0.80

# =============================================================================
# API VALIDATION
# =============================================================================
def test_binance_connection(api_key, secret, testnet):
    try:
        ex = ccxt.binance({'apiKey': api_key, 'secret': secret, 'enableRateLimit': True})
        if testnet: ex.set_sandbox_mode(True)
        ex.fetch_balance()
        return True
    except Exception as e:
        print(f"Connection test error: {e}")
        return False

def validate_api_keys(config):
    print(f"🔐 Validating API key (first 5 chars): {config.BINANCE_API_KEY[:5]}...")
    if not test_binance_connection(config.BINANCE_API_KEY, config.BINANCE_SECRET_KEY, config.USE_TESTNET):
        print("❌ Binance connection failed. Check API keys/permissions.")
        sys.exit(1)
    print("✅ Binance API connected (Mainnet)")

# =============================================================================
# TRADE MEMORY
# =============================================================================
class TradeMemory:
    def __init__(self, config):
        self.config = config
        self.memory = deque(maxlen=config.MEMORY_SIZE)
        self.pattern_success = {}
        self.coin_performance = {}
        os.makedirs("memory", exist_ok=True)
        self.load_memory()
    def add_trade(self, td):
        td['success'] = td.get('pnl',0)>0
        self.memory.append(td)
        self._update_pattern_stats(td)
        self._update_coin_stats(td)
        self.save_memory()
    def _update_pattern_stats(self, td):
        for pat in td.get('pa_patterns',[]):
            if pat not in self.pattern_success:
                self.pattern_success[pat] = {'wins':0,'losses':0,'total_pnl':0}
            if td['success']: self.pattern_success[pat]['wins']+=1
            else: self.pattern_success[pat]['losses']+=1
            self.pattern_success[pat]['total_pnl']+=td.get('pnl',0)
    def _update_coin_stats(self, td):
        c = td['symbol']
        if c not in self.coin_performance:
            self.coin_performance[c] = {'wins':0,'losses':0,'count':0,'avg_pnl':0}
        p = self.coin_performance[c]
        if td['success']: p['wins']+=1
        else: p['losses']+=1
        p['count']+=1
        p['avg_pnl'] = (p['avg_pnl']*(p['count']-1)+td.get('pnl',0))/p['count']
    def get_best_patterns(self, top=3):
        scored = [(p, s['wins']/(s['wins']+s['losses']), s['total_pnl']) for p,s in self.pattern_success.items() if s['wins']+s['losses']>=3]
        scored.sort(key=lambda x: (x[1],x[2]), reverse=True)
        return [x[0] for x in scored[:top]]
    def get_coin_score(self, coin):
        if coin not in self.coin_performance: return 0
        p = self.coin_performance[coin]
        tot = p['wins']+p['losses']
        if tot==0: return 0
        wr = p['wins']/tot
        return (wr*2)-1
    def save_memory(self):
        with open(self.config.MEMORY_FILE, 'wb') as f:
            pickle.dump({'memory':list(self.memory), 'pattern_success':self.pattern_success, 'coin_performance':self.coin_performance}, f)
    def load_memory(self):
        if os.path.exists(self.config.MEMORY_FILE):
            with open(self.config.MEMORY_FILE,'rb') as f:
                data = pickle.load(f)
                self.memory = deque(data.get('memory',[]), maxlen=self.config.MEMORY_SIZE)
                self.pattern_success = data.get('pattern_success',{})
                self.coin_performance = data.get('coin_performance',{})

# =============================================================================
# AUTO OPTIMIZER
# =============================================================================
class AutoOptimizer:
    def __init__(self, config, memory):
        self.config = config
        self.memory = memory
        self.market_regime = 'unknown'
    def detect_market_regime(self, df):
        try:
            close = df['close']
            sma50 = close.rolling(50).mean().iloc[-1]
            sma200 = close.rolling(200).mean().iloc[-1]
            if close.iloc[-1] > sma50 > sma200: return 'bull'
            elif close.iloc[-1] < sma50 < sma200: return 'bear'
            else: return 'ranging'
        except:
            return 'ranging'
    def optimize_indicators(self, df):
        regime = self.detect_market_regime(df)
        if regime == 'bull':
            self.config.TRAILING_ACTIVATION = 2.5
        elif regime == 'bear':
            self.config.TRAILING_ACTIVATION = 1.5
        else:
            self.config.TRAILING_ACTIVATION = 1.0
        self.market_regime = regime
        return {'regime': regime}
    def optimize_strategy_weights(self):
        if len(self.memory.memory) < 5:
            return {'pa_weight':0.5,'ml_weight':0.5}
        recent = list(self.memory.memory)[-20:]
        pa_win = sum(1 for t in recent if t.get('success') and 'PA' in str(t.get('entry_type',''))) / max(1,sum(1 for t in recent if 'PA' in str(t.get('entry_type',''))))
        ml_win = sum(1 for t in recent if t.get('success') and 'ML' in str(t.get('entry_type',''))) / max(1,sum(1 for t in recent if 'ML' in str(t.get('entry_type',''))))
        total = pa_win+ml_win
        if total>0:
            self.config.PRICE_ACTION_WEIGHT = max(0.2, min(0.8, pa_win/total))
            self.config.ML_WEIGHT = 1-self.config.PRICE_ACTION_WEIGHT
        return {'pa_weight':self.config.PRICE_ACTION_WEIGHT, 'ml_weight':self.config.ML_WEIGHT}

# =============================================================================
# FEATURE ENGINEERING & ML
# =============================================================================
class AdaptiveFeatureEngineer:
    @staticmethod
    def calculate_features(df, config):
        if df is None or len(df)<30: return pd.DataFrame()
        df = df.copy()
        close = df['close']
        df[f'sma_{config.SMA_FAST}'] = close.rolling(config.SMA_FAST).mean()
        df[f'sma_{config.SMA_SLOW}'] = close.rolling(config.SMA_SLOW).mean()
        delta = close.diff()
        gain = delta.where(delta>0,0).rolling(config.RSI_PERIOD).mean()
        loss = (-delta.where(delta<0,0)).rolling(config.RSI_PERIOD).mean()
        rs = gain/(loss+1e-10)
        df['rsi'] = 100-(100/(1+rs))
        exp1 = close.ewm(span=config.MACD_FAST).mean()
        exp2 = close.ewm(span=config.MACD_SLOW).mean()
        df['macd'] = exp1-exp2
        df['macd_signal'] = df['macd'].ewm(span=config.MACD_SIGNAL).mean()
        df['volume_ratio'] = df['volume']/df['volume'].rolling(20).mean()
        high,low = df['high'], df['low']
        tr = pd.concat([high-low, abs(high-close.shift()), abs(low-close.shift())], axis=1).max(axis=1)
        df['atr'] = tr.rolling(config.ATR_PERIOD).mean()
        body = abs(close-df['open'])
        df['hammer'] = ((df['low']-df[['open','close']].min(axis=1) > body*2) & (df['high']-df[['open','close']].max(axis=1) < body*0.5)).astype(int)
        df['bullish_engulfing'] = ((df['close']>df['open']) & (df['open']<=df['close'].shift(1)) & (df['close']>=df['open'].shift(1)) & (df['close'].shift(1)<df['open'].shift(1))).astype(int)
        df['near_support'] = (close <= close.rolling(20).min().shift(1)*1.02).astype(int)
        df['resistance_breakout'] = ((close > df['high'].rolling(20).max().shift(1)) & (df['volume_ratio']>1.5)).astype(int)
        return df.dropna()

class EvolutionaryMLTrader:
    def __init__(self, symbol, config):
        self.symbol = symbol
        self.config = config
        self.models = {}
        for tf in config.TRAIN_TIMEFRAMES:
            self.models[tf] = {'rf': RandomForestClassifier(n_estimators=50, max_depth=5, n_jobs=-1),
                               'gb': GradientBoostingClassifier(n_estimators=30, max_depth=3),
                               'scaler': StandardScaler(), 'trained': False}
    def train(self, df, tf):
        if tf not in self.models or len(df)<100: return False
        df = df.copy()
        df['target'] = (df['close'].shift(-3)>df['close']).astype(int)
        df = df.dropna()
        feat = [c for c in df.columns if c not in ['timestamp','open','high','low','close','volume','target']]
        if len(feat)<5: return False
        X = df[feat].iloc[:-10].values
        y = df['target'].iloc[:-10].values
        scaler = self.models[tf]['scaler']
        Xs = scaler.fit_transform(X)
        self.models[tf]['rf'].fit(Xs, y)
        self.models[tf]['gb'].fit(Xs, y)
        self.models[tf]['trained'] = True
        return True
    def predict(self, df, tf):
        if tf not in self.models or not self.models[tf]['trained']:
            return {'signal':0, 'confidence':0}
        try:
            feat = [c for c in df.columns if c not in ['timestamp','open','high','low','close','volume','target']]
            X = df[feat].iloc[-1:].values
            Xs = self.models[tf]['scaler'].transform(X)
            rf_prob = self.models[tf]['rf'].predict_proba(Xs)[0][1]
            gb_prob = self.models[tf]['gb'].predict_proba(Xs)[0][1]
            avg = (rf_prob+gb_prob)/2
            if avg>0.6: return {'signal':1, 'confidence':(avg-0.5)*2, 'prob':avg}
            elif avg<0.4: return {'signal':-1, 'confidence':(0.5-avg)*2, 'prob':avg}
            else: return {'signal':0, 'confidence':0}
        except:
            return {'signal':0, 'confidence':0}

# =============================================================================
# BINANCE API
# =============================================================================
class BinanceAPI:
    def __init__(self, config):
        self.config = config
        self.exchange = ccxt.binance({
            'apiKey': config.BINANCE_API_KEY,
            'secret': config.BINANCE_SECRET_KEY,
            'enableRateLimit': True,
            'options': {'defaultType': 'spot', 'adjustForTimeDifference': True}
        })
        if config.USE_TESTNET:
            self.exchange.set_sandbox_mode(True)
        self.markets = None
        self.load_markets()

    def load_markets(self):
        try:
            self.markets = self.exchange.load_markets()
            logging.info(f"Markets loaded: {len(self.markets)}")
        except Exception as e:
            logging.error(f"Failed to load markets: {e}")
            self.markets = {}

    def _to_float(self, x, default=0.0):
        try: return float(x)
        except: return default

    def _p(self, symbol, price):
        return float(self.exchange.price_to_precision(symbol, price))

    def _a(self, symbol, amount):
        return float(self.exchange.amount_to_precision(symbol, amount))

    def confirm_fill(self, symbol, order_id, retries=12, delay=0.6):
        last = None
        for _ in range(retries):
            o = self.exchange.fetch_order(order_id, symbol)
            last = o
            filled = self._to_float(o.get("filled"))
            avg = o.get("average")
            if (filled and filled > 0) and (avg is not None and self._to_float(avg) > 0):
                return filled, float(avg), o
            info = o.get("info") or {}
            ex_qty = self._to_float(info.get("executedQty"))
            cq = self._to_float(info.get("cummulativeQuoteQty"))
            if ex_qty > 0 and cq > 0:
                return ex_qty, (cq / ex_qty), o
            time.sleep(delay)
        return 0.0, 0.0, last

    def place_tp_sl_spot(self, symbol, side, entry_order_id, tp_price, sl_stop_price, sl_limit_gap=0.001):
        assert side.lower() == "buy", "Only for BUY positions"
        filled_qty, avg_price, entry_order = self.confirm_fill(symbol, entry_order_id)
        logging.info(f"[confirm_fill] filled={filled_qty} avg={avg_price}")
        if filled_qty <= 0:
            raise RuntimeError("Entry not filled")
        qty = self._a(symbol, filled_qty)
        tp_price_f = self._p(symbol, tp_price)
        sl_stop_f = self._p(symbol, sl_stop_price)
        sl_limit_raw = sl_stop_f * (1 - sl_limit_gap)
        sl_limit_f = self._p(symbol, sl_limit_raw)

        print("\n" + "="*60)
        print(f"[DIAGNOSTIC] {symbol} TP/SL calculation")
        print(f"  Entry price (avg): {avg_price:.8f}")
        print(f"  TP price desired:  {tp_price:.8f} -> formatted: {tp_price_f:.8f}")
        print(f"  SL trigger desired:{sl_stop_price:.8f} -> formatted: {sl_stop_f:.8f}")
        print(f"  SL limit gap:      {sl_limit_gap*100:.2f}%")
        print(f"  SL limit raw:      {sl_limit_raw:.8f} -> formatted: {sl_limit_f:.8f}")
        print(f"  Quantity:          {filled_qty:.8f} -> formatted: {qty:.8f}")

        issues = []
        if tp_price_f <= avg_price:
            issues.append(f"TP price ({tp_price_f}) <= entry ({avg_price})")
        if sl_stop_f >= avg_price:
            issues.append(f"SL trigger ({sl_stop_f}) >= entry ({avg_price})")
        if sl_limit_f >= sl_stop_f:
            issues.append(f"SL limit ({sl_limit_f}) >= SL trigger ({sl_stop_f})")
        if sl_limit_f <= 0 or sl_stop_f <= 0 or tp_price_f <= 0:
            issues.append("One of the prices is <= 0")
        if qty <= 0:
            issues.append(f"Quantity after formatting is {qty}")

        if issues:
            print("[ERROR] Validation failed:")
            for issue in issues: print(f"  - {issue}")
            print("="*60 + "\n")
            logging.error(f"TP/SL validation failed for {symbol}: {issues}")
            return {"mode":"NO_PROTECTION","filled_qty":filled_qty,"avg_price":avg_price,
                    "open_orders":[],"sl_trigger":sl_stop_f,"sl_limit":sl_limit_f,"tp_price":tp_price_f,
                    "validation_errors":issues}
        else:
            print("[OK] All validations passed.")
            print("="*60 + "\n")

        try:
            self.exchange.load_markets()
            market = self.exchange.market(symbol)
            binance_symbol = market["id"]
            oco_params = {
                "symbol": binance_symbol,
                "side": "SELL",
                "quantity": self.exchange.amount_to_precision(symbol, qty),
                "price": self.exchange.price_to_precision(symbol, tp_price_f),
                "stopPrice": self.exchange.price_to_precision(symbol, sl_stop_f),
                "stopLimitPrice": self.exchange.price_to_precision(symbol, sl_limit_f),
                "stopLimitTimeInForce": "GTC",
            }
            print(f"[OCO] Sending params: {oco_params}")
            oco_resp = self.exchange.privatePostOrderOco(oco_params)
            logging.info(f"[OCO placed] {oco_resp}")
            oo = self.exchange.fetch_open_orders(symbol)
            return {"mode":"OCO","response":oco_resp,"open_orders":oo,
                    "filled_qty":filled_qty,"avg_price":avg_price,
                    "sl_trigger":sl_stop_f,"sl_limit":sl_limit_f,"tp_price":tp_price_f}
        except Exception as e:
            print(f"[OCO FAILED] {repr(e)}")
            logging.error(f"OCO failed: {repr(e)}")

        tp_order = None
        sl_order = None
        try:
            tp_order = self.exchange.create_limit_sell_order(symbol, qty, tp_price_f)
            logging.info(f"[TP placed] {tp_order}")
        except Exception as e:
            logging.error(f"[TP failed] {repr(e)}")
        try:
            sl_order = self.exchange.create_order(
                symbol=symbol,
                type="STOP_LOSS_LIMIT",
                side="sell",
                amount=qty,
                price=sl_limit_f,
                params={"stopPrice": sl_stop_f, "timeInForce": "GTC"},
            )
            logging.info(f"[SL placed] {sl_order}")
        except Exception as e:
            logging.error(f"[SL failed] {repr(e)}")
        oo = self.exchange.fetch_open_orders(symbol)
        if tp_order is not None and sl_order is not None:
            return {"mode":"SEPARATE","tp_order":tp_order,"sl_order":sl_order,
                    "open_orders":oo,"filled_qty":filled_qty,"avg_price":avg_price,
                    "sl_trigger":sl_stop_f,"sl_limit":sl_limit_f,"tp_price":tp_price_f}
        else:
            logging.warning("[WARNING] TP/SL protection failed. Opening position WITHOUT protection.")
            return {"mode":"NO_PROTECTION","filled_qty":filled_qty,
                    "avg_price":avg_price,"open_orders":oo,
                    "sl_trigger":sl_stop_f,"sl_limit":sl_limit_f,"tp_price":tp_price_f}

    def market_buy(self, symbol, usdt_amount, fallback_qty=None):
        try:
            order = self.exchange.create_order(symbol=symbol, type='market', side='buy',
                                               amount=None, price=None,
                                               params={'quoteOrderQty': usdt_amount})
            if order:
                logging.info(f"✅ Market buy: {symbol} {usdt_amount:.2f} USDT")
                return order
        except Exception as e:
            logging.warning(f"Market buy (quoteOrderQty) failed: {e}")
        if fallback_qty and fallback_qty>0:
            formatted = self._a(symbol, fallback_qty)
            try:
                order = self.exchange.create_market_buy_order(symbol, formatted)
                logging.info(f"✅ Market buy (quantity) {symbol} {formatted}")
                return order
            except Exception as e:
                logging.error(f"Fallback buy failed: {e}")
        return None

    def fetch_balance(self):
        try:
            bal = self.exchange.fetch_balance()
            return bal
        except Exception as e:
            logging.error(f"Balance error: {e}")
            return None

    def fetch_usdt_balance(self):
        bal = self.fetch_balance()
        if bal:
            return float(bal['free'].get('USDT', 0.0))
        return 0.0

    def fetch_coin_balance(self, coin_symbol):
        bal = self.fetch_balance()
        if bal:
            return float(bal['free'].get(coin_symbol, 0.0))
        return 0.0

    def fetch_data(self, symbol, timeframe="15m", limit=100):
        try:
            ohlcv = self.exchange.fetch_ohlcv(symbol, timeframe, limit=limit)
            if not ohlcv: return None
            df = pd.DataFrame(ohlcv, columns=['timestamp','open','high','low','close','volume'])
            df['timestamp'] = pd.to_datetime(df['timestamp'], unit='ms')
            return df
        except Exception as e:
            logging.error(f"Fetch data error {symbol} {timeframe}: {e}")
            return None

# =============================================================================
# PORTFOLIO
# =============================================================================
class Portfolio:
    def __init__(self, config, memory):
        self.config = config
        self.memory = memory
        self.balance = config.INITIAL_CAPITAL
        self.equity = config.INITIAL_CAPITAL
        self.positions = []
        self.total_trades = 0
        self.winning_trades = 0
        self.peak_equity = config.INITIAL_CAPITAL
        self.current_drawdown = 0.0

    def calculate_position_size(self, price, sl, current_balance):
        if current_balance<=0 or price<=0 or sl<=0: return 0
        risk_amount = current_balance * self.config.RISK_PER_TRADE
        sl_dist = abs(price-sl)
        if sl_dist<=0 or sl_dist>price*0.5: return 0
        qty = risk_amount / sl_dist
        notional = qty*price
        if notional < self.config.MIN_NOTIONAL:
            qty = self.config.MIN_NOTIONAL/price
        max_qty = (current_balance*self.config.CAPITAL_USAGE_RATIO)/price
        return min(qty, max_qty)

    def open_position(self, coin, price, qty, sl, tp, analysis, tp_sl_result=None, sl_limit=None):
        if any(p['symbol']==coin and p['status']=='open' for p in self.positions): return None
        self.total_trades += 1
        pos = {
            'id': self.total_trades,
            'symbol': coin,
            'entry': price,
            'qty': qty,
            'sl': sl,
            'tp': tp,
            'sl_limit': sl_limit,
            'status': 'open',
            'open_time': datetime.now().isoformat(),
            'close_time': None,
            'exit': None,
            'close_reason': None,
            'pnl': 0,
            'pnl_pct': 0,
            'entry_type': analysis.get('entry_type','Unknown'),
            'pa_patterns': analysis.get('patterns',[]),
            'breakeven_activated': False,
            'trailing_sl': sl,
            'last_trailing_update': datetime.now(),
            'tp_sl_result': tp_sl_result
        }
        self.positions.append(pos)
        return pos

    def close_position(self, pos, price, reason):
        pos['status'] = 'closed'
        pos['exit'] = price
        pos['close_reason'] = reason
        pos['close_time'] = datetime.now().isoformat()
        pos['pnl'] = (price-pos['entry'])*pos['qty']
        pos['pnl_pct'] = ((price-pos['entry'])/pos['entry'])*100
        if pos['pnl']>0:
            self.winning_trades+=1
        self.memory.add_trade(pos)
        return pos

    def update_equity(self, prices):
        open_pnl = sum(((prices.get(p['symbol'],p['entry'])-p['entry'])*p['qty']) for p in self.positions if p['status']=='open')
        self.equity = self.balance + open_pnl
        if self.equity > self.peak_equity:
            self.peak_equity = self.equity
        self.current_drawdown = (self.peak_equity-self.equity)/self.peak_equity if self.peak_equity>0 else 0

    def check_drawdown_limit(self):
        return self.current_drawdown >= self.config.MAX_DRAWDOWN

    def get_stats(self):
        total = len(self.memory.memory)
        wins = sum(1 for t in self.memory.memory if t.get('success'))
        return {
            'balance': self.balance,
            'equity': self.equity,
            'drawdown': self.current_drawdown*100,
            'total_trades': self.total_trades,
            'win_rate': (wins/total*100) if total>0 else 0,
            'open_positions': len([p for p in self.positions if p['status']=='open'])
        }

# =============================================================================
# TELEGRAM MANAGER
# =============================================================================
class TelegramManager:
    def __init__(self, config, trader):
        self.config = config
        self.trader = trader
        self.enabled = False
        self.app = None
        if not config.TELEGRAM_BOT_TOKEN or not TELEGRAM_AVAILABLE:
            return
        try:
            self.app = Application.builder().token(config.TELEGRAM_BOT_TOKEN).build()
            self._setup_handlers()
            self.enabled = True
        except Exception as e:
            logging.error(f"Telegram init error: {e}")

    def _setup_handlers(self):
        self.app.add_handler(CommandHandler("start", self.cmd_start))
        self.app.add_handler(CommandHandler("help", self.cmd_help))
        self.app.add_handler(CommandHandler("status", self.cmd_status))
        self.app.add_handler(CommandHandler("balance", self.cmd_balance))
        self.app.add_handler(CommandHandler("positions", self.cmd_positions))
        self.app.add_handler(CommandHandler("positions_detail", self.cmd_positions_detail))
        self.app.add_handler(CommandHandler("history", self.cmd_history))
        self.app.add_handler(CommandHandler("stats", self.cmd_stats))
        self.app.add_handler(CommandHandler("memory", self.cmd_memory))
        self.app.add_handler(CommandHandler("export", self.cmd_export))
        self.app.add_handler(CommandHandler("import", self.cmd_import))
        self.app.add_handler(CommandHandler("stop", self.cmd_stop))
        self.app.add_handler(MessageHandler(filters.Document.ALL, self.handle_document))

    async def get_formatted_balance(self):
        if self.trader: return f"💰 الرصيد: ${self.trader.portfolio.balance:,.2f} USDT"
        return ""

    async def cmd_start(self, update, ctx):
        bal = await self.get_formatted_balance()
        msg = f"🤖 AI Trader Pro v4.3.18 (BTC, ETH, BNB, XRP, SOL - 80% capital)\n{bal}\nFixed threshold = 0.05, no consecutive coin trades\n\n📌 Send Excel file to import history.\nUse /stop to shut down."
        await update.message.reply_text(msg)

    async def cmd_help(self, update, ctx):
        msg = ("📖 Commands:\n/status\n/balance\n/positions\n/positions_detail (full SL/TP)\n/history\n/stats\n/memory\n/export\n/import\n/stop")
        await update.message.reply_text(msg)

    async def cmd_status(self, update, ctx):
        stats = self.trader.portfolio.get_stats()
        mode = "LIVE" if not self.trader.config.DRY_RUN else "DRY_RUN"
        msg = f"Mode: {mode}\nEquity: ${stats['equity']:.2f}\nDD: {stats['drawdown']:.1f}%\nOpen: {stats['open_positions']}\nWin Rate: {stats['win_rate']:.1f}%\nThreshold: {self.trader.config.CONFLUENCE_THRESHOLD:.2f}"
        await update.message.reply_text(msg)

    async def cmd_balance(self, update, ctx):
        stats = self.trader.portfolio.get_stats()
        msg = f"Balance: ${stats['balance']:.2f}\nEquity: ${stats['equity']:.2f}\nP&L: ${stats['equity']-self.trader.config.INITIAL_CAPITAL:+.2f}\nDrawdown: {stats['drawdown']:.1f}%"
        await update.message.reply_text(msg)

    async def cmd_positions(self, update, ctx):
        open_pos = [p for p in self.trader.portfolio.positions if p['status']=='open']
        if not open_pos:
            await update.message.reply_text("No open positions")
            return
        lines = ["Open positions:"]
        for p in open_pos:
            price = self.trader.last_prices.get(p['symbol'], p['entry'])
            pnl = ((price-p['entry'])/p['entry'])*100
            lines.append(f"{p['symbol']}: {pnl:+.2f}% (SL: {p['sl']:.8f}, TP: {p['tp']:.8f})")
        await update.message.reply_text("\n".join(lines))

    async def cmd_positions_detail(self, update, ctx):
        open_pos = [p for p in self.trader.portfolio.positions if p['status']=='open']
        if not open_pos:
            await update.message.reply_text("No open positions")
            return
        lines = ["📊 **Open positions (full details)**\n"]
        for p in open_pos:
            symbol = p['symbol']
            entry = p['entry']
            sl_trigger = p.get('sl', 0.0)
            sl_limit = p.get('sl_limit', 0.0)
            tp = p.get('tp', 0.0)
            current_price = self.trader.last_prices.get(symbol, entry)
            pnl_pct = ((current_price - entry) / entry) * 100
            lines.append(
                f"🔹 **{symbol}**\n"
                f"   Entry: ${entry:.4f}\n"
                f"   Current: ${current_price:.4f} ({pnl_pct:+.2f}%)\n"
                f"   Stop trigger: ${sl_trigger:.4f}\n"
                f"   Stop limit:   ${sl_limit:.4f}\n"
                f"   Take profit:  ${tp:.4f}\n"
            )
        await update.message.reply_text("\n".join(lines))

    async def cmd_history(self, update, ctx):
        closed = list(self.trader.memory.memory)[-10:]
        if not closed:
            await update.message.reply_text("No closed trades")
            return
        lines = ["Last 10 trades:"]
        for t in reversed(closed):
            sym = t.get('symbol',''); pnl = t.get('pnl',0); emoji = "✅" if pnl>0 else "❌"
            lines.append(f"{emoji} {sym}: ${pnl:+.2f}")
        await update.message.reply_text("\n".join(lines))

    async def cmd_stats(self, update, ctx):
        stats = self.trader.portfolio.get_stats()
        total = len(self.trader.memory.memory)
        wins = sum(1 for t in self.trader.memory.memory if t.get('success'))
        msg = f"Total trades: {total}\nWins: {wins}\nWin rate: {stats['win_rate']:.1f}%\nNet P&L: ${stats['equity']-self.trader.config.INITIAL_CAPITAL:+.2f}"
        await update.message.reply_text(msg)

    async def cmd_memory(self, update, ctx):
        best = self.trader.memory.get_best_patterns(3)
        patterns = "\n".join(best) if best else "None"
        msg = f"Best patterns:\n{patterns}\nPA weight: {self.trader.config.PRICE_ACTION_WEIGHT:.2f}\nML weight: {self.trader.config.ML_WEIGHT:.2f}"
        await update.message.reply_text(msg)

    async def cmd_export(self, update, ctx):
        if not self.trader.memory.memory:
            await update.message.reply_text("No trades to export")
            return
        df = pd.DataFrame(list(self.trader.memory.memory))
        import tempfile
        with tempfile.NamedTemporaryFile(suffix='.xlsx', delete=False) as tmp:
            df.to_excel(tmp.name, index=False)
            await update.message.reply_document(document=open(tmp.name,'rb'), filename="trades_export.xlsx")
            os.unlink(tmp.name)

    async def cmd_import(self, update, ctx):
        await update.message.reply_text("Please send the Excel file (.xlsx) exported from /export.")

    async def cmd_stop(self, update, ctx):
        if self.trader:
            self.trader.running = False
            await update.message.reply_text("🛑 Bot is shutting down gracefully... Saving memory and exiting.")
            logging.info("Manual stop command received. Shutting down.")
        else:
            await update.message.reply_text("❌ Trader not initialized.")

    async def handle_document(self, update, ctx):
        if not self.trader:
            await update.message.reply_text("❌ Bot not ready.")
            return
        doc = update.message.document
        if not doc.file_name.endswith(('.xlsx', '.xls')):
            await update.message.reply_text("❌ Please send an Excel file (.xlsx or .xls)")
            return
        file = await doc.get_file()
        import tempfile
        with tempfile.NamedTemporaryFile(suffix='.xlsx', delete=False) as tmp:
            await file.download_to_drive(tmp.name)
            tmp_path = tmp.name
        try:
            df = pd.read_excel(tmp_path)
            required = ['symbol', 'pnl', 'entry', 'exit']
            if not all(c in df.columns for c in required):
                await update.message.reply_text("❌ File missing required columns. Export using /export first.")
                os.unlink(tmp_path)
                return
            trades_imported = 0
            for _, row in df.iterrows():
                trade = {
                    'symbol': row['symbol'],
                    'pnl': float(row['pnl']),
                    'entry': float(row['entry']),
                    'exit': float(row['exit']),
                    'qty': float(row.get('qty', 0)),
                    'pnl_pct': float(row.get('pnl_pct', 0)),
                    'entry_type': row.get('entry_type', 'IMPORTED'),
                    'close_reason': row.get('close_reason', ''),
                    'open_time': row.get('open_time', datetime.now().isoformat()),
                    'close_time': row.get('close_time', datetime.now().isoformat()),
                    'success': float(row['pnl']) > 0,
                    'pa_patterns': []
                }
                self.trader.memory.add_trade(trade)
                trades_imported += 1
            await self.trader._evolutionary_retrain()
            if not self.trader.running:
                self.trader.running = True
                asyncio.create_task(self.trader._trading_loop())
            await update.message.reply_text(f"✅ Imported {trades_imported} trades.\n🧠 Memory size: {len(self.trader.memory.memory)}\n🚀 LIVE trading started (80% capital, fixed threshold).")
        except Exception as e:
            await update.message.reply_text(f"❌ Error reading file: {e}")
        finally:
            os.unlink(tmp_path)

    async def notify_trade(self, position, action="open"):
        if not self.enabled: return
        if action=="open":
            bal = await self.get_formatted_balance()
            sl_trigger = position.get('sl', 0.0)
            sl_limit   = position.get('sl_limit', 0.0)
            tp_price   = position.get('tp', 0.0)
            msg = (f"🟢 New trade #{position['id']}\n"
                   f"{position['symbol']}\n"
                   f"Entry: ${position['entry']:.4f}\n"
                   f"Stop trigger: ${sl_trigger:.4f}\n"
                   f"Stop limit:  ${sl_limit:.4f}\n"
                   f"Take profit: ${tp_price:.4f}\n"
                   f"{bal}")
            if position.get('tp_sl_result',{}).get('mode') == 'NO_PROTECTION':
                msg += "\n⚠️ WARNING: Position opened WITHOUT TP/SL (protection failed). Monitor manually."
        else:
            emoji = "✅" if position.get('pnl',0)>0 else "❌"
            msg = f"{emoji} Closed #{position['id']}\n{position['symbol']}\nP&L: ${position.get('pnl',0):+.2f} - {position.get('close_reason','')}"
        try:
            await self.app.bot.send_message(chat_id=self.config.TELEGRAM_CHAT_ID, text=msg)
        except Exception as e:
            logging.error(f"Telegram send error: {e}")

    async def send_message(self, text):
        if not self.enabled: return
        try:
            await self.app.bot.send_message(chat_id=self.config.TELEGRAM_CHAT_ID, text=text[:4000])
        except:
            pass

    async def start_polling(self):
        if not self.enabled: return
        try:
            await self.app.initialize()
            await self.app.start()
            asyncio.create_task(self.app.updater.start_polling())
            logging.info("Telegram polling started")
        except Exception as e:
            logging.error(f"Polling error: {e}")

# =============================================================================
# MAIN TRADER (includes SOL, fixed threshold, prevents consecutive same coin)
# =============================================================================
class EvolutionaryAITrader:
    def __init__(self):
        print("🤖 AI Trader Pro v4.3.18 - BTC, ETH, BNB, XRP, SOL (80% Capital)")
        self.config = Config()
        print(f"🔑 Using API key: {self.config.BINANCE_API_KEY[:5]}...")
        validate_api_keys(self.config)
        os.makedirs(self.config.LOGS_DIR, exist_ok=True)
        os.makedirs("memory", exist_ok=True)
        logging.basicConfig(level=logging.INFO, format='%(asctime)s - %(message)s')
        self.logger = logging.getLogger(__name__)

        self.api = BinanceAPI(self.config)
        self.memory = TradeMemory(self.config)
        self.optimizer = AutoOptimizer(self.config, self.memory)
        self.telegram = TelegramManager(self.config, self)
        self.portfolio = Portfolio(self.config, self.memory)

        self.selected_coins = ["BTC/USDT", "ETH/USDT", "BNB/USDT", "XRP/USDT", "SOL/USDT"]
        self.ml_models = {c: EvolutionaryMLTrader(c, self.config) for c in self.selected_coins}
        self.running = False
        self.last_prices = {}
        self.last_optimization = datetime.now()
        self.last_retrain = datetime.now()
        self.last_coin_selection = datetime.now()
        self.last_balance_sync = datetime.now()
        self.current_regime = 'unknown'
        self.cooldown_tracker = {}
        self.trades_since_last_export = 0
        self.last_trailing_check = datetime.now()
        self.last_trade_attempt = {}

        # منع تكرار نفس العملة
        self.last_closed_coin = None

    async def initialize(self):
        real_bal = self.api.fetch_usdt_balance()
        if real_bal>0:
            self.portfolio.balance = real_bal
            self.portfolio.peak_equity = real_bal
            self.logger.info(f"💰 Initial real balance: ${real_bal:.2f}")
        await self.telegram.start_polling()
        await self.telegram.send_message("🤖 Bot started. Trading BTC, ETH, BNB, XRP, SOL with 80% capital.\nATR+Fallback SL/TP & Trailing Stop active.\nFixed threshold = 0.05, no consecutive same coin")
        self.logger.info("Waiting for Excel import...")

    async def _evolutionary_retrain(self):
        for coin in self.selected_coins:
            for tf in self.config.TRAIN_TIMEFRAMES:
                df = self.api.fetch_data(coin, tf, 300)
                if df is not None:
                    df = AdaptiveFeatureEngineer.calculate_features(df, self.config)
                    if not df.empty:
                        self.ml_models[coin].train(df, tf)
        self.last_retrain = datetime.now()

    async def analyze_with_evolution(self, coin):
        df_1h = self.api.fetch_data(coin, "1h", 150)
        if df_1h is None or len(df_1h)<30:
            return {'signal':0,'confidence':0}
        df_1h = AdaptiveFeatureEngineer.calculate_features(df_1h, self.config)
        if df_1h.empty:
            return {'signal':0,'confidence':0}
        latest = df_1h.iloc[-1]
        price = latest['close']
        patterns = []
        score = 0
        if latest.get('bullish_engulfing',0)==1:
            patterns.append('Bullish_Engulfing'); score+=3
        if latest.get('hammer',0)==1 and latest.get('near_support',0)==1:
            patterns.append('Hammer_at_Support'); score+=4
        if latest.get('resistance_breakout',0)==1:
            patterns.append('Breakout'); score+=3
        ml_signals = []
        for tf in self.config.ANALYSIS_TIMEFRAMES:
            df_tf = self.api.fetch_data(coin, tf, 100)
            if df_tf is not None:
                df_tf = AdaptiveFeatureEngineer.calculate_features(df_tf, self.config)
                if not df_tf.empty:
                    pred = self.ml_models[coin].predict(df_tf, tf)
                    if pred.get('signal')==1:
                        ml_signals.append(pred.get('confidence',0))
        ml_conf = sum(ml_signals)/len(ml_signals) if ml_signals else 0
        coin_score = self.memory.get_coin_score(coin)
        final = (score/6)*self.config.PRICE_ACTION_WEIGHT + ml_conf*self.config.ML_WEIGHT*((coin_score+1)/2)
        if final > self.config.CONFLUENCE_THRESHOLD:
            return {'signal':1, 'confidence':final, 'patterns':patterns, 'price':price}
        else:
            return {'signal':0, 'confidence':final}

    async def get_best_candidates(self):
        candidates = []
        now = datetime.now()
        for coin in self.selected_coins:
            # skip if this coin was the last closed one
            if self.last_closed_coin and coin == self.last_closed_coin:
                self.logger.info(f"Skipping {coin} because it was the last closed coin.")
                continue
            if any(p['symbol'] == coin and p['status'] == 'open' for p in self.portfolio.positions):
                continue
            if coin in self.cooldown_tracker:
                elapsed = (now - self.cooldown_tracker[coin]).total_seconds() / 60
                if elapsed < self.config.COOLDOWN_MINUTES:
                    continue
            if coin in self.last_trade_attempt:
                if (now - self.last_trade_attempt[coin]).total_seconds() < 60:
                    continue
            analysis = await self.analyze_with_evolution(coin)
            if analysis['signal'] == 1:
                candidates.append({'coin': coin, 'score': analysis['confidence'], 'analysis': analysis})
        candidates.sort(key=lambda x: x['score'], reverse=True)
        return candidates

    async def execute_trade_unified(self, coin, analysis):
        try:
            if any(p['symbol'] == coin and p['status'] == 'open' for p in self.portfolio.positions):
                self.logger.warning(f"Cancelled duplicate attempt for {coin}: position already open")
                return False
            if len([p for p in self.portfolio.positions if p['status'] == 'open']) >= self.config.MAX_OPEN_POSITIONS:
                return False
            self.last_trade_attempt[coin] = datetime.now()

            price = analysis['price']

            if self.config.USE_ATR_SLTP:
                df_atr = self.api.fetch_data(coin, self.config.ATR_TIMEFRAME, 50)
                atr = price * 0.02
                if df_atr is not None and len(df_atr) >= self.config.ATR_PERIOD:
                    high, low, close = df_atr['high'], df_atr['low'], df_atr['close']
                    tr = pd.concat([high-low,
                                    abs(high-close.shift()),
                                    abs(low-close.shift())], axis=1).max(axis=1)
                    atr_val = tr.rolling(self.config.ATR_PERIOD).mean().iloc[-1]
                    if not pd.isna(atr_val) and atr_val > 0:
                        atr = atr_val
                sl_trigger = price - (atr * self.config.ATR_SL_MULTIPLIER)
                tp_price   = price + (atr * self.config.ATR_TP_MULTIPLIER)

                sl_trigger_f = self.api._p(coin, sl_trigger)
                tp_price_f   = self.api._p(coin, tp_price)

                if tp_price_f <= price or sl_trigger_f >= price:
                    self.logger.warning(
                        f"ATR‑based TP/SL invalid ({tp_price_f}, {sl_trigger_f}). Falling back to fixed %."
                    )
                    sl_trigger = price * (1 - self.config.SL_PERCENT)
                    tp_price   = price * (1 + self.config.TP_PERCENT)
            else:
                sl_trigger = price * (1 - self.config.SL_PERCENT)
                tp_price   = price * (1 + self.config.TP_PERCENT)

            sl_trigger = self.api._p(coin, sl_trigger)
            tp_price   = self.api._p(coin, tp_price)

            if tp_price <= price or sl_trigger >= price:
                self.logger.warning(f"Invalid TP/SL after fallback for {coin}: TP {tp_price} SL {sl_trigger}")
                return False

            risk_amount = self.portfolio.balance * self.config.RISK_PER_TRADE
            if risk_amount < self.config.MIN_NOTIONAL: risk_amount = self.config.MIN_NOTIONAL
            usdt_amount = min(risk_amount, self.portfolio.balance * self.config.CAPITAL_USAGE_RATIO)
            fallback_qty = self.portfolio.calculate_position_size(price, sl_trigger, self.portfolio.balance)
            order = self.api.market_buy(coin, usdt_amount, fallback_qty)
            if not order: return False

            result = self.api.place_tp_sl_spot(
                symbol=coin,
                side="buy",
                entry_order_id=order.get('id'),
                tp_price=tp_price,
                sl_stop_price=sl_trigger,
                sl_limit_gap=0.001
            )
            mode = result.get('mode')
            filled_qty = result.get('filled_qty', 0)
            filled_price = result.get('avg_price', price)
            sl_limit = result.get('sl_limit', 0.0)
            if filled_qty <= 0:
                filled_qty = float(order.get('filled', 0))
                filled_price = float(order.get('price', price))

            if mode in ('OCO', 'SEPARATE', 'NO_PROTECTION'):
                self.portfolio.balance -= filled_qty * filled_price
                pos = self.portfolio.open_position(
                    coin, filled_price, filled_qty, sl_trigger, tp_price,
                    {'confidence': analysis['confidence'], 'entry_type': 'LIVE', 'patterns': analysis.get('patterns', [])},
                    tp_sl_result=result,
                    sl_limit=sl_limit
                )
                if pos:
                    oo = result.get('open_orders', [])
                    for o in oo:
                        if o.get('type') == 'STOP_LOSS_LIMIT':
                            pos['sl_order_id'] = o['id']
                        elif o.get('type') == 'LIMIT' and o.get('side') == 'sell':
                            pos['tp_order_id'] = o['id']
                    if 'orderListId' in result.get('response', {}):
                        pos['oco_order_list_id'] = result['response']['orderListId']

                    print(f"✅ {coin} opened | Entry: {filled_price:.4f} | SL: {sl_trigger:.4f} | TP: {tp_price:.4f}")
                    await self.telegram.notify_trade(pos, "open")
                return True
            else:
                self.logger.error(f"Unknown mode {mode}, not opening position")
                return False
        except Exception as e:
            self.logger.error(f"Trade exec error {coin}: {e}")
            return False

    async def _replace_stop_order(self, pos, new_stop_price):
        symbol = pos['symbol']
        try:
            if 'sl_order_id' in pos:
                try:
                    self.api.exchange.cancel_order(pos['sl_order_id'], symbol)
                    self.logger.info(f"🗑️ Cancelled SL order {pos['sl_order_id']}")
                except Exception as e:
                    self.logger.warning(f"Could not cancel SL order: {e}")
            elif 'oco_order_list_id' in pos:
                try:
                    self.api.exchange.cancel_order(pos['oco_order_list_id'], symbol)
                    self.logger.info(f"🗑️ Cancelled OCO order list {pos['oco_order_list_id']}")
                except Exception as e:
                    self.logger.warning(f"Could not cancel OCO: {e}")
            else:
                open_orders = self.api.exchange.fetch_open_orders(symbol)
                for o in open_orders:
                    if o['type'] == 'STOP_LOSS_LIMIT':
                        self.api.exchange.cancel_order(o['id'], symbol)
                        self.logger.info(f"🗑️ Cancelled stop order {o['id']}")

            qty = self.api._a(symbol, pos['qty'])
            sl_limit = new_stop_price * 0.999
            sl_limit = self.api._p(symbol, sl_limit)
            new_sl = self.api._p(symbol, new_stop_price)

            order = self.api.exchange.create_order(
                symbol=symbol,
                type='STOP_LOSS_LIMIT',
                side='sell',
                amount=qty,
                price=sl_limit,
                params={'stopPrice': new_sl, 'timeInForce': 'GTC'}
            )
            pos['sl_order_id'] = order['id']
            self.logger.info(f"✅ New SL placed at {new_sl}")
        except Exception as e:
            self.logger.error(f"Failed to replace stop order for {symbol}: {e}")

    async def update_trailing_stops(self):
        for pos in self.portfolio.positions:
            if pos['status'] != 'open':
                continue
            symbol = pos['symbol']
            current_price = self.last_prices.get(symbol)
            if current_price is None:
                continue
            entry = pos['entry']
            pnl_pct = (current_price - entry) / entry * 100

            if self.config.BREAKEVEN_ACTIVATION > 0 and not pos.get('breakeven_activated'):
                if pnl_pct >= self.config.BREAKEVEN_ACTIVATION:
                    await self._replace_stop_order(pos, entry)
                    pos['breakeven_activated'] = True
                    pos['trailing_sl'] = entry
                    self.logger.info(f"⚖️ {symbol} moved SL to breakeven (entry)")

            if self.config.TRAILING_STOP and pnl_pct >= self.config.TRAILING_ACTIVATION:
                if self.config.USE_ATR_SLTP:
                    df_atr = self.api.fetch_data(symbol, self.config.ATR_TIMEFRAME, 50)
                    trail_distance = current_price * 0.015
                    if df_atr is not None and len(df_atr) >= self.config.ATR_PERIOD:
                        high, low, close = df_atr['high'], df_atr['low'], df_atr['close']
                        tr = pd.concat([high-low, abs(high-close.shift()), abs(low-close.shift())], axis=1).max(axis=1)
                        atr_val = tr.rolling(self.config.ATR_PERIOD).mean().iloc[-1]
                        if not pd.isna(atr_val) and atr_val > 0:
                            trail_distance = atr_val * self.config.ATR_SL_MULTIPLIER
                    new_sl = current_price - trail_distance
                else:
                    new_sl = current_price * (1 - self.config.SL_PERCENT)

                old_sl = pos.get('trailing_sl', pos['sl'])
                if new_sl > old_sl:
                    await self._replace_stop_order(pos, new_sl)
                    pos['trailing_sl'] = new_sl
                    self.logger.info(f"📈 {symbol} trailing SL raised to {new_sl:.4f}")

    async def _trading_loop(self):
        self.running = True
        await self.telegram.send_message("🚀 LIVE trading loop started (80% capital). Use /stop to shut down.")
        while self.running:
            try:
                await self.update_all_prices()

                if (datetime.now()-self.last_balance_sync).total_seconds()>=60:
                    await self.sync_balance()
                    await self.sync_positions_with_exchange()
                    self.last_balance_sync = datetime.now()

                if (datetime.now()-self.last_retrain).total_seconds() >= self.config.RETRAIN_INTERVAL_HOURS*3600:
                    await self._evolutionary_retrain()

                if (datetime.now()-self.last_optimization).total_seconds() >= self.config.AUTO_OPTIMIZE_INTERVAL*3600:
                    df = self.api.fetch_data("BTC/USDT", "1h", 100)
                    if df is not None:
                        self.optimizer.optimize_indicators(df)
                    self.last_optimization = datetime.now()

                if self.config.TRAILING_STOP and (datetime.now() - self.last_trailing_check).total_seconds() >= self.config.TRAILING_UPDATE_INTERVAL:
                    await self.update_trailing_stops()
                    self.last_trailing_check = datetime.now()

                if (datetime.now() - self.last_coin_selection).total_seconds() >= 120:
                    candidates = await self.get_best_candidates()
                    opened = False
                    for cand in candidates:
                        if len([p for p in self.portfolio.positions if p['status']=='open']) >= self.config.MAX_OPEN_POSITIONS:
                            break
                        success = await self.execute_trade_unified(cand['coin'], cand['analysis'])
                        if success:
                            opened = True
                            break
                    if not opened:
                        self.logger.info("No suitable coin found")
                    self.last_coin_selection = datetime.now()

                if datetime.now().minute % 5 == 0:
                    stats = self.portfolio.get_stats()
                    self.logger.info(f"[LIVE] Balance: ${stats['balance']:.2f} Equity: ${stats['equity']:.2f} Open: {stats['open_positions']} Thresh: {self.config.CONFLUENCE_THRESHOLD:.2f}")
                    for pos in self.portfolio.positions:
                        if pos['status'] == 'open':
                            symbol = pos['symbol']
                            entry = pos['entry']
                            sl_trigger = pos.get('sl', 0.0)
                            sl_limit = pos.get('sl_limit', 0.0)
                            tp = pos.get('tp', 0.0)
                            current_price = self.last_prices.get(symbol, entry)
                            pnl_pct = ((current_price - entry) / entry) * 100
                            print(f"   {symbol}: Entry {entry:.4f} Current {current_price:.4f} ({pnl_pct:+.2f}%) SL trig {sl_trigger:.4f} SL lim {sl_limit:.4f} TP {tp:.4f}")

                await asyncio.sleep(10)
            except KeyboardInterrupt:
                self.logger.info("KeyboardInterrupt received, stopping.")
                break
            except Exception as e:
                self.logger.error(f"Loop error: {e}")
                await asyncio.sleep(10)
        self.memory.save_memory()
        self.logger.info("Trading loop ended. Bot shutdown complete.")

    async def update_all_prices(self):
        coins = set(self.selected_coins)
        for pos in self.portfolio.positions:
            if pos['status']=='open':
                coins.add(pos['symbol'])
        for coin in coins:
            try:
                ticker = self.api.exchange.fetch_ticker(coin)
                self.last_prices[coin] = ticker['last']
            except:
                pass

    async def sync_balance(self):
        if not self.config.DRY_RUN:
            real = self.api.fetch_usdt_balance()
            if real>0:
                self.portfolio.balance = real
                open_val = sum((self.last_prices.get(p['symbol'],p['entry'])*p['qty']) for p in self.portfolio.positions if p['status']=='open')
                self.portfolio.equity = real + open_val
                if self.portfolio.equity > self.portfolio.peak_equity:
                    self.portfolio.peak_equity = self.portfolio.equity
                self.portfolio.current_drawdown = (self.portfolio.peak_equity - self.portfolio.equity)/self.portfolio.peak_equity if self.portfolio.peak_equity>0 else 0

    async def sync_positions_with_exchange(self):
        if self.config.DRY_RUN:
            return
        for pos in self.portfolio.positions:
            if pos['status'] != 'open':
                continue
            coin_base = pos['symbol'].replace('/USDT', '')
            real_qty = await asyncio.to_thread(self.api.fetch_coin_balance, coin_base)
            if real_qty < pos['qty'] * 0.999:
                self.logger.info(f"Position {pos['symbol']} closed externally (balance {real_qty:.8f} < {pos['qty']:.8f})")
                current_price = self.last_prices.get(pos['symbol'], pos['entry'])
                self.portfolio.close_position(pos, current_price, "External close")
                await self.telegram.notify_trade(pos, "close")
                self.cooldown_tracker[pos['symbol']] = datetime.now()
                # set last closed coin to prevent consecutive trades
                self.last_closed_coin = pos['symbol']
                self.logger.info(f"🔒 Last closed coin set to {self.last_closed_coin}")

async def main():
    trader = EvolutionaryAITrader()
    await trader.initialize()
    while not trader.running:
        await asyncio.sleep(1)
    while trader.running:
        await asyncio.sleep(1)
    print("Bot terminated.")

if __name__ == "__main__":
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        print("\nGoodbye.")

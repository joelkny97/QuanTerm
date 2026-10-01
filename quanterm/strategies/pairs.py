"""Two-leg mean-reversion signals trained only on prior synchronized closes."""
from collections import deque
from math import isfinite, log
import numpy as np
from .base import PairStrategy

PAIR_STRATEGIES = ('pair_ratio', 'pair_ols')


class PairMeanReversion(PairStrategy):
    def __init__(self, method='pair_ratio', lookback=20, entry=2.0, exit=0.5, stop=4.0):
        if method not in PAIR_STRATEGIES:
            raise ValueError('choose pair_ratio or pair_ols')
        if type(lookback) is not int or not 3 <= lookback <= 500:
            raise ValueError('pair lookback must be an integer in [3, 500]')
        if not all(isfinite(x) for x in (entry,exit,stop)) or not 0 <= exit < entry < stop:
            raise ValueError('require 0 <= exit < entry < stop')
        self.method,self.lookback,self.entry,self.exit,self.stop=method,lookback,entry,exit,stop
        self.reset()

    def reset(self):
        self.history=deque(maxlen=self.lookback)
        self.direction=0
        self.weights=(0.0,0.0)

    def flatten(self):
        self.direction=0
        self.weights=(0.0,0.0)

    def on_prices(self, a, b):
        if not all(isfinite(x) and x>0 for x in (a,b)):
            raise ValueError('pair prices must be finite and positive')
        result=None
        if len(self.history)==self.lookback:
            prices=np.asarray(self.history)
            beta=1.0
            if self.method=='pair_ratio':
                spread=np.log(prices[:,0]/prices[:,1])
                current=log(a/b)
            else:
                x,y=prices[:,1],prices[:,0]
                variance=float(np.sum((x-x.mean())**2))
                beta=float(np.sum((x-x.mean())*(y-y.mean()))/variance) if variance>1e-12 else float('nan')
                alpha=float(y.mean()-beta*x.mean())
                spread=y-alpha-beta*x
                current=a-alpha-beta*b
            std=float(np.std(spread,ddof=1))
            if not isfinite(beta) or beta<=0 or not isfinite(std) or std<=1e-12:
                self.direction=0;self.weights=(0.0,0.0)
                result={'zscore':None,'hedge_ratio':None,'weights':self.weights,'reason':'degenerate_window_flat'}
            else:
                z=float((current-spread.mean())/std)
                previous=self.direction
                if abs(z)>=self.stop:
                    self.direction=0
                    reason='spread_stop'
                elif self.direction and (abs(z)<=self.exit or (self.direction>0 and z>=0) or (self.direction<0 and z<=0)):
                    self.direction=0
                    reason='mean_reversion_exit'
                elif not self.direction and abs(z)>=self.entry:
                    self.direction=-1 if z>0 else 1
                    reason='spread_entry'
                else:
                    reason='hold'
                if not self.direction:
                    self.weights=(0.0,0.0)
                elif self.direction!=previous:
                    notional_ratio=1.0 if self.method=='pair_ratio' else beta*b/a
                    self.weights=(self.direction/(1+notional_ratio),-self.direction*notional_ratio/(1+notional_ratio))
                result={'zscore':z,'hedge_ratio':beta,'weights':self.weights,'reason':reason}
        self.history.append((a,b))
        return result

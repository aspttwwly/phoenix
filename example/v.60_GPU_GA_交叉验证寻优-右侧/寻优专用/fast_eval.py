#!/usr/bin/env python3
# -*- coding: utf-8 -*-

import numpy as np

def fast_eval(close_prices, open_prices, short_ma, long_ma, short_vwap, long_vwap,
              threshold, stop_loss_N1, stop_loss_N2, take_profit_N1):
    """
    快速评估函数 - 用于Transformer粗寻优阶段
    使用简化的策略逻辑，速度 << 1 ms
    
    参数:
    - close_prices: 收盘价数组
    - open_prices: 开盘价数组  
    - short_ma: 短期均线数组
    - long_ma: 长期均线数组
    - short_vwap: 短期VWAP数组
    - long_vwap: 长期VWAP数组
    - threshold: 阈值
    - stop_loss_N1, stop_loss_N2: 止损倍数
    - take_profit_N1: 第一阶段止盈倍数
    
    返回:
    - total_profit: 总收益
    - max_drawdown: 最大回撤
    """
    
    if len(close_prices) < 50:
        return -1e6, 1e6
    
    # 简化的策略逻辑
    position = 0
    entry_price = 0
    total_profit = 0
    max_drawdown = 0
    current_drawdown = 0
    
    # 计算ATR (简化版)
    high_low = np.abs(close_prices[1:] - close_prices[:-1])
    atr = np.mean(high_low[-20:]) if len(high_low) >= 20 else np.mean(high_low)
    
    for i in range(1, len(close_prices)):
        if position == 0:
            # 检查买入条件
            ma_diff_ratio = (short_ma[i] - long_ma[i]) / abs(long_ma[i]) if long_ma[i] != 0 else 0
            vwap_condition = short_vwap[i] > long_vwap[i]
            
            if ma_diff_ratio > threshold and vwap_condition:
                position = 100
                entry_price = open_prices[i]
        
        elif position > 0:
            # 计算当前收益
            current_profit = (close_prices[i] - entry_price) * position
            total_profit += current_profit
            
            # 计算回撤
            if current_profit < 0:
                current_drawdown = abs(current_profit)
                max_drawdown = max(max_drawdown, current_drawdown)
            
            # 检查止损/止盈条件
            first_stop = entry_price - stop_loss_N1 * atr
            second_stop = entry_price - stop_loss_N2 * atr
            first_profit = entry_price + take_profit_N1 * atr
            if position == 100:
                if close_prices[i] < first_stop or close_prices[i] > first_profit:
                    position = 50
            elif position == 50:
                if close_prices[i] < second_stop:
                    position = 0
    
    return total_profit, max_drawdown

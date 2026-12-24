# This Python file uses the following encoding: utf-8
# @author runhey
# github https://github.com/runhey
from datetime import timedelta, datetime
from time import sleep

import random

from module.server.i18n import I18n
from tasks.BondlingFairyland.config import BondlingMode
from tasks.Component.GeneralBattle.general_battle import GeneralBattle
from tasks.BondlingFairyland.assets import BondlingFairylandAssets
from tasks.BondlingFairyland.config_battle import BattleConfig

from module.logger import logger




class BondlingBattle(GeneralBattle, BondlingFairylandAssets):

    def run_battle(self, battle_config: BattleConfig, limit_count: int = None) -> bool:
        """
        :return: 如果结契成功返回True，否则返回False
        """
        logger.hr("General battle start", 2)
        self.current_count += 1
        logger.info(f'Current tasks: {I18n.trans_zh_cn(self.config.task.command)}')
        logger.info(f'Current count: {self.current_count} / {limit_count}')

        task_run_time = datetime.now() - self.start_time
        # 格式化时间，只保留整数部分的秒
        task_run_time_seconds = timedelta(seconds=int(task_run_time.total_seconds()))
        logger.info(f'Current times: {task_run_time_seconds} / {self.limit_time}')

        if self.check_load():
            # 首先要判断进入战斗的界面
            self.green_mark(battle_config.green_enable, battle_config.green_mark)

        # 进入战斗过程
        return self.catch_battle_wait(battle_config.random_click_swipt_enable)


    def check_load(self) -> bool:
        """
        检查战斗时候的加载动画
        如何是还在加载种，有那个要准备的按钮，就返回True
        如果已经进入战斗了，就返回False
        :return:
        """
        while 1:
            self.screenshot()
            if self.appear(self.I_BUFF):
                return True
            if self.appear(self.I_EXIT):
                return False

    def catch_battle_wait(self, random_click_swipt_enable: bool) -> bool:
        """
        重写一个 战斗等待
        :return: 如果捕获成功返回True，否则返回False
        """
        self.device.stuck_record_add('BATTLE_STATUS_S')
        self.device.click_record_clear()
        # 有时候 只会点击 获得奖励和开始战斗
        # 战斗过程 随机点击和滑动 防封
        logger.info("Start battle process")
        win: bool = False
        bondling_mode = self.config.bondling_fairyland.bondling_config.bondling_mode
        cap_again = bondling_mode in [BondlingMode.MODE3, BondlingMode.MODE4]
        cap_cnt, max_cap = 0, 10
        while 1:
            # 捕获次数超过最大次数限制, 则不再进行捕获
            if cap_cnt >= max_cap:
                cap_again = False
            self.screenshot()
            # ⚠️ 下面这些 appear 检查共用同一张截图（self.appear 不会再截图）。
            # 原实现是多个独立 if 顺序执行，同一帧里能点出两下：日志 180+ 对
            # BATTLE_FAIL_ABANDON -> 0.13~0.15s -> BATTLE_FAIL（同屏两个模板都命中）。
            # 现在每个分支点完就随机等一段并 continue，保证一次截图只做一个动作。
            # 如果出现捕获成功
            if self.appear_then_click(self.I_CAP_SUCCESS, action=self.C_CAP_SUCCESS):
                win = True
                sleep(random.uniform(0.5, 1.0))
                continue
            # 连续结契捕获失败
            if self.appear_then_click(self.I_CAP_FAILURE, action=self.C_CAP_SUCCESS):
                win = False
                sleep(random.uniform(0.5, 1.0))
                continue
            # 非连续结契且单次抓捕失败
            if not cap_again and self.appear_then_click(self.I_BATTLE_FAIL_ABANDON):
                win = False
                sleep(random.uniform(0.6, 1.2))
                continue
            # 连续结契则继续结契
            if cap_again and self.appear_then_click(self.I_CAP_AGAIN):
                self.device.click_record_clear()  # 需要10次结契因此清空点击记录
                cap_cnt += 1
                sleep(random.uniform(0.5, 1.0))
                continue
            # 如果领奖励
            if self.appear(self.I_REWARD, threshold=0.6):
                break
            if self.appear_then_click(self.I_WIN, threshold=0.6):
                sleep(random.uniform(0.6, 1.2))
                continue
            if self.appear_then_click(self.I_BATTLE_SUCCESS, threshold=0.6):
                sleep(random.uniform(0.5, 1.0))
                continue
            if self.appear_then_click(self.I_BATTLE_FAIL, threshold=0.6):
                sleep(random.uniform(0.5, 1.0))
                continue
            # 如果开启战斗过程随机滑动
            if random_click_swipt_enable:
                self.random_click_swipt()

        # 确定获得奖励 无论是胜利还是失败
        if win:
            logger.info("Catch success")
        else:
            logger.info("Catch failure")
        while 1:
            self.screenshot()
            # 如果出现领奖励
            # 原来 appear_then_click(..., interval=1.5) 是固定 1.5s 节流：
            # 日志 1025 次 GB_REWARD 几乎全部精确 1.50~1.51s 一档。
            # 改成显式点击（随机区域 C_REWARD_1/2/3）+ 随机等待。
            if self.appear(self.I_REWARD):
                action_click = random.choice([self.C_REWARD_1, self.C_REWARD_2, self.C_REWARD_3])
                self.click(action_click)
                sleep(random.uniform(1.1, 1.9))
                continue
            if self.appear_then_click(self.I_WIN, threshold=0.6):
                sleep(random.uniform(0.6, 1.2))
                continue
            # 原 interval=1 固定节流 → 日志 BATTLE_SUCCESS 连续多次精确 1.2s 一档
            if self.appear_then_click(self.I_BATTLE_SUCCESS, threshold=0.6):
                sleep(random.uniform(0.6, 1.3))
                continue
            if self.appear_then_click(self.I_BATTLE_FAIL_ABANDON):
                sleep(random.uniform(0.6, 1.2))
                continue
            if self.appear_then_click(self.I_BATTLE_FAIL, threshold=0.6):
                sleep(random.uniform(0.6, 1.2))
                continue
            if not self.appear(self.I_REWARD):
                break
        logger.info("Get reward")
        return win

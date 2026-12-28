# This Python file uses the following encoding: utf-8
# @author runhey
# github https://github.com/runhey
import time
import re
import random
from cached_property import cached_property

from tasks.base_task import BaseTask
from tasks.Component.GeneralBattle.general_battle import GeneralBattle
from tasks.GameUi.game_ui import GameUi
from tasks.GameUi.page import page_realm_raid, page_main, page_shikigami_records
from tasks.RealmRaid.assets import RealmRaidAssets
from tasks.RealmRaid.config import RealmRaid, RaidMode, AttackNumber, WhenAttackFail
from tasks.Component.SwitchSoul.switch_soul import SwitchSoul
from tasks.Component.GeneralBattle.battle_wait import (
    OptionPrepareDefault, battle_wait_options, battle_wait_strategy,
)


from module.logger import logger
from module.exception import TaskEnd
from module.atom.image_grid import ImageGrid
from module.atom.image import RuleImage
from module.atom.click import RuleClick


class ScriptTask(GeneralBattle, GameUi, SwitchSoul, RealmRaidAssets):
    medal_grid: ImageGrid = None
    # 连续多少次读不出突破券数量（用于区分「OCR 失败」和「真的没票」）
    ticket_unreadable: int = 0

    def run(self):
        self.run_2()

    def read_ticket(self, retry: int = 3) -> tuple:
        """
        读取右上角的突破券数量，返回 (当前张数, 总上限)，彻底读不到返回 None

        为什么需要这个函数：
        O_NUMBER 是 DigitCounter 模式，它先用 ocr_single_line 走一遍，再把结果里
        非数字非 "/" 的字符全部丢掉。这个 ROI 只有 80x39，中间那条 "/" 很细，
        实测经常被漏掉 —— 例如界面显示 "7/30"，识别成 "730"，
        ocr_str_digit_counter 匹配不到 "(\\d+)/(\\d+)" 就返回 (0, 0, 0)。
        而 (0, 0, 0) 只代表「这一次没读出来」，**绝不等于 0 张票**。
        :param retry: 重试次数
        :return: (当前张数, 总上限) / None
        """
        for i in range(retry):
            self.screenshot()
            # 主通道：DigitCounter，形如 "7/30" -> (7, 23, 30)
            cu, res, total = self.O_NUMBER.ocr(self.device.image)
            if total > 0 and cu + res == total:
                return cu, total
            # 兜底通道：Single 模式。DigitCounter 丢 "/" 时这里通常还能读到 "7/30"
            text = self.O_TEXT.ocr(self.device.image)
            match = re.search(r'(\d{1,3})\s*/\s*(\d{1,3})', str(text))
            if match:
                current, total = int(match.group(1)), int(match.group(2))
                if total > 0 and current <= total:
                    logger.info(f'Read ticket by O_TEXT: {current}/{total}')
                    return current, total
            if i == 0:
                # 第一次读不到：可能是三胜奖励/开箱弹窗、聊天框挡住了右上角，
                # 沿用旧逻辑先把弹窗点掉（它内部会等到重新出现 "x/y" 才返回）
                logger.info('Cannot read ticket, try to clear the popup and read again')
                self.reward_detect_click(False)
            else:
                logger.info(f'Cannot read ticket number ({i + 1}/{retry}), retry')
                time.sleep(random.uniform(0.3, 0.6))
        return None

    def is_ticket(self) -> bool:
        """
        如果没有票了，那么就返回False
        :return:
        """
        self.wait_until_appear(self.I_BACK_RED)
        ticket = self.read_ticket()
        if ticket is None:
            # 读不出来不等于没票，宁可继续也不要误杀任务
            logger.warning(f'Cannot read ticket number, assume ticket exists')
            return True
        if ticket[0] == 0:
            logger.warning(f'Execute round failed, no ticket ({ticket[0]}/{ticket[1]})')
            return False
        return True

    def medal_fire(self) -> bool:
        """
        点击勋章
        :return:
        """
        # 点击勋章的挑战 和挑战
        time.sleep(random.uniform(0.15, 0.35))
        is_click = False
        while 1:
            self.screenshot()

            if self.appear(self.I_FIRE, threshold=0.8):
                break

            # 2026-12-21 日志 RES_SOUL_RAID 存在 1.5s 固定节拍（interval=1.5 节流）。
            # 改成显式点击 + 随机等待。
            if self.appear(self.I_SOUL_RAID):
                self.click(self.I_SOUL_RAID)
                time.sleep(random.uniform(0.8, 1.6))
                while 1:
                    self.screenshot()
                    if self.appear(self.I_SOUL_RAID):
                        self.click(self.I_SOUL_RAID)
                        time.sleep(random.uniform(0.8, 1.6))
                        continue
                    if not self.appear(self.I_SOUL_RAID, threshold=0.6):
                        break
                continue

            target = self.medal_grid.find_anyone(self.device.image)
            if target:
                # 原 appear_then_click(target, interval=2)：固定 2s 节流，改随机等待
                self.click(target)
                time.sleep(random.uniform(1.5, 2.5))
                is_click = not is_click

            if is_click:
                continue
        logger.info(f'Click Medal')

        # 点击挑战
        self.wait_until_appear(self.I_FIRE)
        while 1:
            self.screenshot()
            if self.appear(self.I_FIRE):
                self.click(self.I_FIRE)
                time.sleep(random.uniform(1.0, 2.0))
                continue
            if not self.appear(self.I_FIRE, threshold=0.8):
                break
        logger.info(f'Click {self.I_FIRE.name}')

    def execute_round(self, config: RealmRaid) -> bool:
        """
        执行一轮 除非票不够，一直到到九次
        :return:
        """
        # 如果没有票了，就退出
        if not self.is_ticket():
            return False

        # 判断是退四打九还是全部打
        if config.raid_config.raid_mode == RaidMode.NORMAL:
            logger.info(f'Execute round, retreat four attack nine')
            self.medal_fire()
            self.run_general_battle_back(config.general_battle_config)

            self.medal_fire()
            self.run_general_battle_back(config.general_battle_config)

            self.medal_fire()
            self.run_general_battle_back(config.general_battle_config)

            self.medal_fire()
            self.run_general_battle_back(config.general_battle_config)

        # 打九次
        for i in range(9):
            if not self.is_ticket():
                return False
            self.medal_fire()
            self.run_general_battle(config.general_battle_config)
            self.wait_until_appear(self.I_BACK_RED)

        return True

    # ------------------------------------------------------------------------------------------------------------------
    def run_2(self):
        con = self.config.realm_raid
        self.ticket_unreadable = 0
        if con.switch_soul_config.enable:
            self.ui_get_current_page()
            self.ui_goto(page_shikigami_records)
            self.run_switch_soul(con.switch_soul_config.switch_group_team)
        if con.switch_soul_config.enable_switch_by_name:
            self.ui_get_current_page()
            self.ui_goto(page_shikigami_records)
            self.run_switch_soul_by_name(con.switch_soul_config.group_name, con.switch_soul_config.team_name)

        self.ui_get_current_page()
        self.ui_goto(page_realm_raid)

        # 有呱太活动的时候第一次进入还会 出现一个弹窗
        self.screenshot()
        if self.appear(self.I_FROG_RAID):
            logger.info(f'Click {self.I_FROG_RAID.name}')
            while 1:
                self.screenshot()
                if not self.appear(self.I_FROG_RAID):
                    break
                if self.appear(self.I_FROG_RAID):
                    self.click(self.I_FROG_RAID)
                    time.sleep(random.uniform(0.5, 1.0))
                    continue
        # 判断是否是呱太活动
        frog = self.is_frog(True)
        if frog:
            logger.info(f'Frog raid')

        # 跟踪本任务实际设置的阵容锁定状态；状态不变时跳过 ensure_lock 的额外截图，
        # 识别完票数后即可直接选择下一个目标。
        game_lock_state = None

        # 开始循环
        success = True
        last_battle = True  # 记录上一次战斗的结果
        # 更改循环顺序
        while 1:
            self.screenshot()
            #看到弹窗点掉，不然会卡死
            if self.appear(self.I_FRESH_ENSURE):
                logger.info("Pop-up detected: Refresh Confirmation. Clicking Confirm.")
                self.click(self.I_FRESH_ENSURE)
                time.sleep(random.uniform(0.8, 1.6))
                continue
            # 检查票数
            if not self.check_ticket(con.raid_config.number_base):
                break
            # 挑战次数
            if self.current_count >= con.raid_config.number_attack:
                logger.info(f'Current count {self.current_count}, max count {con.raid_config.number_attack}')
                break
            # ----------------------------------------开始进攻
            medal, index = self.find_one(False)
            if not medal and not index:
                # 已经没有可以挑战的了，只能刷新
                if con.raid_config.when_attack_fail == WhenAttackFail.CONTINUE:
                    logger.info('No one can attack and then refresh')
                    if self.check_refresh():
                        continue
                    else:
                        success = False
                        break
                else:
                    logger.info('No one can attack, break')
                    # 检查是否有“刷新确认”弹窗挡路
                    if self.appear(self.I_FRESH_ENSURE):
                        logger.info("Closing obstructing refresh dialog (Click Ensure)...")
                        # 点击“确定”来完成刷新（或者你可以改成点取消）
                        self.click(self.I_FRESH_ENSURE)
                        time.sleep(random.uniform(0.8, 1.6))
                    success = False
                    break
            # 判断是不是左上角第一个
            lock_before = con.general_battle_config.lock_team_enable
            try:
                if index == 1:
                    logger.info('Now is the first one')
                    if con.raid_config.exit_four:
                        logger.info('Exit four enable')
                        # 退四的 4 次试探必须保持不锁阵容，锁定阵容会自动准备/进战斗。
                        if game_lock_state is not False:
                            self.ensure_lock(False)
                            game_lock_state = False
                        con.general_battle_config.lock_team_enable = False
                        self.fire(index)
                        self.run_general_battle_back(con.general_battle_config, exit_four=True)
                        self.fire(index)
                        self.run_general_battle_back(con.general_battle_config, exit_four=True)
                        self.fire(index)
                        self.run_general_battle_back(con.general_battle_config, exit_four=True)
                        self.fire(index)
                        self.run_general_battle_back(con.general_battle_config, exit_four=True)
                    # 左上角退四后的实战，以及未开退四时的左上角，同样锁定阵容省掉准备点击。
                    if game_lock_state is not True:
                        self.ensure_lock(True)
                        game_lock_state = True
                    con.general_battle_config.lock_team_enable = True
                elif self.check_medal_is_frog(frog, medal, index):
                    # 如果挑战的这只是呱太的话，就要把锁定改为不锁定
                    if game_lock_state is not False:
                        self.ensure_lock(False)
                        game_lock_state = False
                    con.general_battle_config.lock_team_enable = False
                else:
                    # 其他位置直接锁定阵容：游戏自动准备，battle_before/battle_wait 都不再点准备。
                    if game_lock_state is not True:
                        self.ensure_lock(True)
                        game_lock_state = True
                    con.general_battle_config.lock_team_enable = True
                self.fire(index, refresh=False)
                last_battle = self.run_general_battle(con.general_battle_config)
            finally:
                con.general_battle_config.lock_team_enable = lock_before
            # 检查是否每三次领一个奖励
            if self.reward_detect_click(False):
                logger.info('Rewards of three wins')
                continue
            # 刷新 >> 如果勾选了三次刷新并且到达了三次，就刷新
            if con.raid_config.three_refresh and self.appear(self.I_RR_THREE, threshold=0.8):
                logger.info('Three refresh')
                if self.check_refresh():
                    continue
                else:
                    success = False
                    break
            # 刷新 >> 如果上一轮的失败并且勾选了失败刷新，就刷新
            if not last_battle and con.raid_config.when_attack_fail == WhenAttackFail.REFRESH:
                logger.info('Battle lost and then refresh')
                if self.check_refresh():
                    continue
                else:
                    success = False
                    break
            # 如果上一轮失败 -> 退出
            if not last_battle and con.raid_config.when_attack_fail == WhenAttackFail.EXIT:
                logger.info('Battle lost and exit')
                break


        # 关掉个人突破页面，回到探索页，再回庭院。
        #
        # 这里原来写的是 self.ui_click(self.I_BACK_RED, self.I_CHECK_EXPLORATION)，
        # 2026-11-11 换 UI 之后它变成了**不打日志的无限空转**：
        #   stop  I_CHECK_EXPLORATION 在新版探索页上只有 0.23（阈值 0.65），永不出现；
        #   click I_BACK_RED 在探索页上是 -0.08，也认不出来。
        #   ui_click 的循环体是「stop 出现？没有 → click 认得出？没有 → continue」，
        #   于是一帧一帧截图死循环，票刷完后永远卡在探索页（13:16 实测）。
        # 改成：只要还认得出个人突破的关闭键就点，认不出来就当已经退出来了。
        # 用次数上限而不是无限循环，避免弹窗挡住时又变成另一种卡死。
        for _ in range(6):
            self.screenshot()
            if not self.appear(self.I_BACK_RED):
                break
            self.click(self.I_BACK_RED)
            time.sleep(random.uniform(0.5, 1.0))

        self.ui_get_current_page()
        self.ui_goto(page_main)
        self.set_next_run(task='RealmRaid', success=success, finish=True)
        raise TaskEnd








    # ----------------------------------------------------------------------------------------------------------------------
    # 2023.7.21 改版个人突破

    def ensure_lock(self, lock_team_enable: bool):
        """
        确保锁定阵容
        :param lock_team_enable:
        :return:
        """
        if lock_team_enable:
            while 1:
                self.screenshot()
                if self.appear(self.I_UNLOCK):
                    self.click(self.I_UNLOCK)
                    time.sleep(random.uniform(0.5, 1.0))
                    continue
                if self.appear(self.I_UNLOCK_2):
                    self.click(self.I_UNLOCK_2)
                    time.sleep(random.uniform(0.5, 1.0))
                    continue
                if self.appear(self.I_LOCK_2, threshold=0.9):
                    break
                if self.appear(self.I_LOCK, threshold=0.9):
                    break
            logger.info(f'Click {self.I_UNLOCK.name}')
        else:
            while 1:
                self.screenshot()
                if self.appear(self.I_LOCK):
                    self.click(self.I_LOCK)
                    time.sleep(random.uniform(0.5, 1.0))
                    continue
                if self.appear(self.I_LOCK_2):
                    self.click(self.I_LOCK_2)
                    time.sleep(random.uniform(0.5, 1.0))
                    continue
                if self.appear(self.I_UNLOCK_2, threshold=0.9):
                    break
                if self.appear(self.I_UNLOCK, threshold=0.9):
                    break
            logger.info(f'Click {self.I_LOCK.name}')

    def is_frog(self, screenshot: bool=True) -> bool:
        """
        判断是不是呱太活动
        :return:
        """
        if screenshot:
            self.screenshot()
        if self.appear(self.I_FROG_MEDAL):
            return True
        return False

    def check_ticket(self, base: int=0) -> bool:
        """
        检查是不是有票， 检查这个票是否大于等于基准
        :param base:
        :return:
        """
        if base < 0 or base > 30:
            logger.warning(f'It is not a valid base {base}')
            base = 0
        self.wait_until_appear(self.I_BACK_RED)
        self.screenshot()

        ticket = self.read_ticket()
        if ticket is None:
            # 抗抖动：奖励弹窗、开箱动画、聊天框都可能遮住右上角，
            # 偶尔一两次读不出来就先跳过本轮检查，不要把整个任务结束掉
            self.ticket_unreadable += 1
            if self.ticket_unreadable <= 3:
                logger.warning(f'Cannot read ticket number ({self.ticket_unreadable}/3), '
                               f'continue this round instead of stopping the task')
                return True
            self.ticket_unreadable = 0
            logger.warning('Execute raid failed, ticket number keeps unreadable')
            return False

        cu, total = ticket
        if cu == 0:
            # 单次读到 0 不下结论：可能是个别数字被误读，隔一会儿再确认一次
            logger.info(f'Ticket seems to be 0 ({cu}/{total}), double check')
            time.sleep(random.uniform(0.5, 0.9))
            confirm = self.read_ticket(retry=2)
            if confirm is not None:
                cu, total = confirm
        self.ticket_unreadable = 0

        if cu == 0:
            logger.warning(f'Execute raid failed, no ticket ({cu}/{total})')
            return False
        elif cu < base:
            logger.warning(f'Execute raid failed, ticket is not enough ({cu}/{total} < {base})')
            return False
        logger.info(f'Ticket {cu}/{total}')
        return True

    @cached_property
    def order_medal(self) -> ImageGrid:
        order_attack = self.config.realm_raid.raid_config.order_attack
        support_number = [0, 1, 2, 3, 4, 5]
        match = {
            0: self.I_MEDAL_0,
            1: self.I_MEDAL_1,
            2: self.I_MEDAL_2,
            3: self.I_MEDAL_3,
            4: self.I_MEDAL_4,
            5: self.I_MEDAL_5,
        }
        order = order_attack.replace(' ', '').replace('\n', '')
        order = re.split(r'>', order)
        order = [int(i) for i in order]
        order = [i for i in order if i in support_number]

        images = []
        for i in order:
            images.append(match[i])
        return ImageGrid(images)

    @cached_property
    def partition(self) -> list[RuleClick]:
        return [self.C_PARTITION_1, self.C_PARTITION_2, self.C_PARTITION_3, self.C_PARTITION_4, self.C_PARTITION_5,
                self.C_PARTITION_6, self.C_PARTITION_7, self.C_PARTITION_8, self.C_PARTITION_9]

    def find_one(self, screenshot: bool=True) -> tuple:
        """
        找到一个可以打的，并且检查一下是不是这一个的是第几个的
        我们约定次序是：从左到右 上到下
        1 2 3
        4 5 9
        7 8 9
        :return: 返回的第一个参数是一个RuleImage, 第二个参数是位置信息
        如果没有找到，返回None, None
        """
        if screenshot:
            self.screenshot()
        image = self.device.image
        # https://github.com/runhey/OnmyojiAutoScript/issues/71
        # 如果开始失败后继挑战剩下的
        if self.config.realm_raid.raid_config.when_attack_fail == WhenAttackFail.CONTINUE:
            for i, roi in enumerate(self.false_roi):
                self.false_image.roi_back = roi
                if not self.appear(self.false_image):
                    continue
                logger.info(f'Position {i+1} is a failed')
                x, y, w, h = self.partition[i].roi_back
                image[y:y+h, x:x+w, ...] = 0
        # -----------------------------------------------------
        target = self.order_medal.find_anyone(image)
        if target:
            center = target.front_center()
            for i, click in enumerate(self.partition):
                x1, x2, y1, y2 = click.roi_front[0], click.roi_front[0] + click.roi_front[2], \
                                 click.roi_front[1], click.roi_front[1] + click.roi_front[3]
                if x1 < center[0] < x2 and y1 < center[1] < y2:
                    logger.info(f'Find one medal [{target}], order is {i + 1}')
                    return target, i + 1

        return None, None

    def check_medal_is_frog(self, is_activity: False, target: RuleImage, order: int) -> bool:
        """
        检查这个是不是呱太，为此之前你还需要判断是不是 处于呱太活动的
        :param target:
        :param is_activity: 如果不是呱太活动，那么就不需要检查了
        :param order:
        :return:
        """
        if not is_activity:
            return False
        # 好像呱太的位置是只有 789这三个
        if order < 7:
            return False
        # 有时候四星可能和五星的混一起
        if target != self.I_MEDAL_5 and target != self.I_MEDAL_4:
            return False
        match_ocr = {
            1: self.O_FROG_1,
            2: self.O_FROG_2,
            3: self.O_FROG_3,
            4: self.O_FROG_4,
            5: self.O_FROG_5,
            6: self.O_FROG_6,
            7: self.O_FROG_7,
            8: self.O_FROG_8,
            9: self.O_FROG_9,
        }
        target_ocr = match_ocr[order]
        self.screenshot()
        if target_ocr.ocr(self.device.image) == 20:
            logger.info(f'Find frog medal [{target}]')
            return True
        return False

    def reward_detect_click(self, screenshot: bool=True) -> bool:
        """
        检测是否出现 每三次就有奖励的界面, 有就领取
        :return:
        """
        if screenshot:
            self.screenshot()
        # 由于更改识别顺序，退出战斗之后，需要先等待回到个人突破界面，即识别到红色退出按钮，再进行奖励判断
        self.wait_until_appear(self.I_BACK_RED)
        text = self.O_TEXT.ocr(self.device.image)
        # 识别突破卷区域，如果识别到了且其中含有文字，即有聊天框遮挡则进入循环，等待三胜奖励出现并点击，循环退出条件为识别到票（即*/*的形式）
        if text != "":
            if re.search(r'[\u4e00-\u9fff]', text):
                while 1:
                    self.screenshot()
                    result = self.O_TEXT.ocr(self.device.image)
                    if not re.search(r'[\u4e00-\u9fff]', result) and re.search(r'(\d+)/(\d+)', result):
                        return True
                    if self.appear(self.I_SOUL_RAID):
                        self.click(self.I_SOUL_RAID)
                        time.sleep(random.uniform(0.8, 1.6))
                        continue

        # if self.appear(self.I_SOUL_RAID):
        #     self.screenshot()
        #     # 稳定一次的截图时间
        #     # 再次判断是否出现的
        #     if not self.appear(self.I_SOUL_RAID):
        #         return False
        #     while 1:
        #         self.screenshot()
        #         if not self.appear(self.I_SOUL_RAID, threshold=0.7):
        #             return True
        #         if self.appear_then_click(self.I_SOUL_RAID, interval=1.5):
        #             continue

    def check_refresh(self, screenshot: bool=True) -> bool:
        """
        检查是否出现了刷新的按钮
        如果可以刷新就刷新，返回True
        如果在CD中，就返回False
        :return:
        """
        if screenshot:
            self.screenshot()
        if not self.appear(self.I_FRESH):
            logger.info(f'No find refresh button and it is in CD')
            return False
        while 1:
            self.screenshot()
            if self.appear(self.I_FRESH_ENSURE):
                break
            if self.appear(self.I_FRESH):
                self.click(self.I_FRESH)
                time.sleep(random.uniform(0.5, 1.0))
                continue
        while 1:
            self.screenshot()
            if not self.appear(self.I_FRESH_ENSURE):
                return True
            if self.appear(self.I_FRESH_ENSURE):
                self.click(self.I_FRESH_ENSURE)
                time.sleep(random.uniform(0.5, 1.0))
                continue

    def _random_click_in(self, x: int, y: int, w: int, h: int, control_name: str = 'random_click'):
        """
        在 (x, y, w, h) 矩形内随机取点点击。

        风控：固定像素的重复点击（每场都精确落在同一个坐标上）是最容易被判定为脚本的
        行为特征。所有「清弹窗 / 点空白处」都必须走随机坐标，而不是写出死的 device.click。
        """
        self.device.click(x=random.randint(x, x + w), y=random.randint(y, y + h),
                          control_name=control_name)

    def fire(self, order: int, refresh: bool = True):
        """
        挑战
        :param order:  第几个
        :param refresh: True 时先重新截图；False 复用调用方刚拍的截图（退四等待后必须用 True）
        :return:
        """
        # 退四等待结束后上一张截图已过期；普通流程复用刚识别票数的截图，避免多余截图拖慢选人。
        if refresh:
            self.screenshot()
        retry_clean = 0
        while not self.appear(self.I_RR_PERSON):
            if retry_clean >= 20:
                # 原版这里只打日志不退出：标题一直认不出来时会无限「每 1.5 秒点同一固定坐标」，
                # 既是卡死，也是最典型的脚本特征。到上限就放弃这次，交回上层重新判断。
                logger.warning(f"Title still not found after {retry_clean} retries, abort this fire")
                return

            logger.info("Title not found! Checking for popups or rewards...")

            # 如果看到了“刷新确认”弹窗 (I_FRESH_ENSURE 是右边的确定)
            if self.appear(self.I_FRESH_ENSURE):
                logger.info("Refresh popup detected! Clicking CANCEL (Red Button).")
                # 取消按钮区域（原固定点 530,460），区域内随机点击
                self._random_click_in(515, 445, 30, 30, control_name='fresh_cancel')
                time.sleep(random.uniform(1.0, 1.6))
                self.screenshot()
                continue

            # 点击屏幕正上方安全区（原固定点 640,50），避免误触右下角"刷新"按钮；
            # 改为安全区内随机点，不再每次精确落在同一像素上。
            logger.info("Clicking safe area to clear rewards...")
            self._random_click_in(610, 32, 60, 38, control_name='clear_reward')
            time.sleep(random.uniform(1.2, 2.0))
            self.screenshot()
            retry_clean += 1

        click = self.partition[order - 1]

        # 进攻循环：进入时复用刚验证标题的当前截图；每次点击并等待后再截图。
        while 1:
            # 双重保险：如果在进攻阶段又弹出了窗口，也把它关掉
            if self.appear(self.I_FRESH_ENSURE):
                logger.info("Refresh popup blocking attack! Clicking CANCEL.")
                self._random_click_in(515, 445, 30, 30, control_name='fresh_cancel')
                time.sleep(random.uniform(0.8, 1.4))
                self.screenshot()
                continue

            if not self.appear(self.I_RR_PERSON, threshold=0.8):
                break
            # https://github.com/runhey/OnmyojiAutoScript/issues/1692
            if self.appear(self.I_SOUL_RAID):
                self.click(self.I_SOUL_RAID)
                time.sleep(random.uniform(0.8, 1.6))
                self.screenshot()
                continue
            if self.appear(self.I_FIRE):
                self.click(self.I_FIRE)
                time.sleep(random.uniform(0.5, 1.0))
                self.screenshot()
                continue
            # 选人后约 0.5s 再点进攻（0.3~0.5s 随机等待 + 截图/识别开销）。
            self.click(click)
            time.sleep(random.uniform(0.3, 0.5))
            self.screenshot()
            continue

        logger.info(f'Click fire {order} success')

    @cached_property
    def false_roi(self) -> list:
        width = 86
        height = 64
        x1 = 386
        x2 = 714
        x3 = 1047
        y1 = 143
        y2 = 277
        y3 = 414
        return [
            [x1, y1, width, height],  # 左上角
            [x2, y1, width, height],
            [x3, y1, width, height],
            [x1, y2, width, height],  # 左中
            [x2, y2, width, height],
            [x3, y2, width, height],
            [x1, y3, width, height],  # 左下
            [x2, y3, width, height],
            [x3, y3, width, height],
        ]

    @cached_property
    def false_image(self):
        return RuleImage(roi_front=(0 ,0, 63, 32),
                         roi_back=(0, 0, 100, 100),
                         threshold=0.8,
                         method="Template matching",
                         file="./tasks/RyouToppa/dev/loser_sign_1.png")

    def battle_wait(self, *args, **kwargs):
        lock_team = bool(self.config.realm_raid.general_battle_config.lock_team_enable)
        with battle_wait_options(prepare=OptionPrepareDefault(lock_team=lock_team)):
            return self._battle_wait_configured(*args, **kwargs)

    @battle_wait_strategy()
    def _battle_wait_configured(self, *args, **kwargs):
        return self.battle_wait_with_strategy(*args, **kwargs)


if __name__ == "__main__":
    from module.config.config import Config
    from module.device.device import Device
    config = Config('oas1')
    device = Device(config)
    t = ScriptTask(config, device)

    t.run()


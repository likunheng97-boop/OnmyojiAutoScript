# This Python file uses the following encoding: utf-8
# @author runhey
# github https://github.com/runhey
import time

import importlib
from pathlib import Path

from datetime import datetime
from time import sleep

import random
from collections import deque
from module.atom.click import RuleClick
from module.atom.gif import RuleGif
from module.atom.image import RuleImage
from module.atom.list import RuleList
from module.atom.ocr import RuleOcr
from module.base.decorator import run_once
from module.base.timer import Timer
from module.exception import (GameNotRunningError, GamePageUnknownError)
from module.logger import logger
from tasks.Component.GeneralBattle.assets import GeneralBattleAssets
from tasks.GameUi.assets import GameUiAssets
from tasks.GameUi.page import Page, PageRegistry, page_main, random_click
from tasks.Restart.assets import RestartAssets
from tasks.SixRealms.assets import SixRealmsAssets
from tasks.base_task import BaseTask
from tasks.ActivityShikigami.assets import ActivityShikigamiAssets

# 未知页面上可能压着一个模态确认弹窗。这时左上角返回键的模板仍然能匹配上
# （弹窗是半透明的、返回键在弹窗框外面），但点击全被弹窗吃掉，于是
# try_close_unknown_page 在同一个返回键上连点，直到 device 看门狗抛
# GameTooManyClickError，任务直接被打挂。
# 见 log/error/1793371346094 / 1793371374579（2026-10-30 22:42，oas2 游戏重启后
# 停在「确认退出组队面板吗？」上，返回键点了 6 次无效）。
# 文字实测位于 1280×720 的 x≈518~735 / y≈306~332，ROI (300,250,700,140) OCR 命中 0.95；
# 金色「确定」按钮实测 box=(664,407,180,72)，红色「取消」在 (436,407,180,65)。
O_CONFIRM_EXIT = RuleOcr(roi=(300, 250, 700, 140), area=(300, 250, 700, 140),
                         mode="Full", method="Default", keyword="",
                         name="confirm_exit")
C_CONFIRM_EXIT_OK = RuleClick(roi_front=(664, 407, 180, 72),
                              roi_back=(664, 407, 180, 72),
                              name="confirm_exit_ok")

# 战斗结算 / 「点击屏幕继续」类界面（胜利后的贪食鬼结算、失败结算）不属于任何 ui page，
# 但点一下就回房间或庭院。实例启动时游戏若正停在这里，原逻辑只会点 random_click()
# 的"安全空地"——它刻意避开屏幕底部的按钮栏，正好点不到「点击屏幕继续」，几次之后
# 判 GamePageUnknownError 并强杀重启游戏。
# 见 log/error/1794070816085 与 1794070816452（2026-11-08 01:00:16 oas1 / oas2 同一秒
# 双双报 Game page unknown，报错截图就是贪食鬼结算屏 +「点击屏幕继续」）。
# 文字实测出现在 y≈555~585（胜利结算）与 y≈679~709（失败结算的第二处），
# ROI (300,540,700,200) 一网打尽；落点沿用底部空白 (720,645,200,70)，避开中间那排头像。
O_SETTLE_CONTINUE = RuleOcr(roi=(300, 540, 700, 200), area=(300, 540, 700, 200),
                            mode="Full", method="Default", keyword="",
                            name="settle_continue")
C_SETTLE_CONTINUE = RuleClick(roi_front=(720, 645, 200, 70),
                              roi_back=(720, 645, 200, 70),
                              name="settle_continue")

# 未知页面恢复的等待与点击上限：等待区间刻意放宽，所有恢复动作都有真正的点击次数上限。
# 超限交给异常处理走重开，而不是在关不掉的弹窗/结算页上继续无效点击。
UNKNOWN_CONFIRM_WAIT_RANGE = (1.0, 2.5)
UNKNOWN_CLOSE_WAIT_RANGE = (0.8, 2.0)
UNKNOWN_SETTLE_WAIT_RANGE = (1.8, 4.8)
UNKNOWN_SAFE_CLICK_WAIT_RANGE = (2.5, 5.5)
UNKNOWN_MAX_CLOSE_ATTEMPTS = 6
UNKNOWN_MAX_SETTLE_ATTEMPTS = 3
UNKNOWN_MAX_SAFE_CLICK_ATTEMPTS = 3


class GameUi(BaseTask, GameUiAssets):
    ui_current: Page = None
    ui_close = [GameUiAssets.I_BACK_MALL, GeneralBattleAssets.I_CONFIRM,
                BaseTask.I_UI_BACK_RED, BaseTask.I_UI_BACK_YELLOW,
                GameUiAssets.I_BACK_FRIENDS, GameUiAssets.I_BACK_DAILY,
                GameUiAssets.I_REALM_RAID_GOTO_EXPLORATION,
                GameUiAssets.I_SIX_GATES_GOTO_EXPLORATION, SixRealmsAssets.I_EXIT_SIXREALMS,
                ActivityShikigamiAssets.I_SKIP_BUTTON, ActivityShikigamiAssets.I_RED_EXIT, BaseTask.I_UI_BACK_BLUE]

    def __init__(self, config, device):
        super().__init__(config, device)
        # 初始化时动态导入所有 page 模块
        self._import_all_pages()

    @staticmethod
    def _import_all_pages():
        """动态加载 tasks/**/page.py"""
        base_dir = Path(__file__).resolve().parent.parent  # tasks 目录
        for task_dir in base_dir.iterdir():
            if not task_dir.is_dir():
                continue
            page_file = task_dir / "page.py"
            if not page_file.exists():
                continue
            module_name = f"tasks.{task_dir.name}.page"
            spec = importlib.util.spec_from_file_location(module_name, page_file)
            if spec and spec.loader:
                module = importlib.util.module_from_spec(spec)
                spec.loader.exec_module(module)

    @property
    def ui_pages(self) -> list[Page]:
        return PageRegistry.all()

    def ui_page_appear(self, page: Page, skip_first_screenshot: bool = True, interval: float = None):
        """
        判断当前页面是否为page
        """
        self.maybe_screenshot(skip_first_screenshot)
        if isinstance(page.check_button, list):
            for button in page.check_button:
                if self.appear(button, interval):
                    return True
            return False
        return self.appear(page.check_button, interval)

    def ui_wait_until_appear(self, page: Page, timeout: float = 5, interval: float = 0.5,
                             skip_first_screenshot: bool = True) -> bool:
        """
        等待页面出现
        :param page: 等待的页面
        :param timeout: 超时时间
        :param interval: 检查间隔时间
        :param skip_first_screenshot:
        :return: 页面出现返回True, 否则返回False
        """
        logger.info(f'Waiting for {page}')
        timeout_timer = Timer(timeout).start()
        while not timeout_timer.reached():
            if self.ui_page_appear(page, skip_first_screenshot, interval=interval):
                return True
            skip_first_screenshot = False
        return False

    def ui_get_current_page(self, skip_first_screenshot=True) -> Page:
        """
        获取当前页面
        :param skip_first_screenshot:
        :return:
        """
        logger.info("UI get current page")

        @run_once
        def app_check():
            if not self.device.app_is_running():
                raise GameNotRunningError("Game not running")

        @run_once
        def minicap_check():
            if self.config.script.device.control_method == "uiautomator2":
                self.device.uninstall_minicap()

        @run_once
        def rotation_check():
            self.device.get_orientation()

        timeout = Timer(10, count=20).start()
        # 未知页面的关闭尝试预算。原实现每"成功"点到一次关闭按钮就重置 timeout，
        # 遇到关不掉的模态弹窗会一直重复点到看门狗抛 GameTooManyClickError。
        # 现在各类恢复动作都有真正的点击次数上限，超限抛 GamePageUnknownError，
        # 交由 script.py 的异常处理走 Restart，而不是继续做无效点击。
        close_attempt = 0
        settle_attempt = 0
        unknown_click_attempt = 0
        # 未知页面时"戳一下安全处"之前先空转刷新的次数。见下方 else 分支的说明：
        # 页面判定失败常常只是淡出动画未播完，此时乱戳会点进庭院的功能入口。
        stale_refresh = 0
        max_stale_refresh = 2
        while 1:
            self.maybe_screenshot(skip_first_screenshot)
            skip_first_screenshot = False
            # 如果10S还没有到底，那么就抛出异常
            if timeout.reached():
                break
            # Known pages
            for page in self.ui_pages:
                if not page.check_button:
                    continue
                if self.ui_page_appear(page=page, interval=None):
                    logger.attr("UI", page.name)
                    self.ui_current = page
                    return page
            # Try to close unknown page
            # 最后一次点击若已生效，下一轮会在上面的已知页面判定里直接返回；仍未知则到上限退出。
            if close_attempt >= UNKNOWN_MAX_CLOSE_ATTEMPTS:
                logger.warning(f'Unknown page not closed after {close_attempt} close attempts, give up')
                break
            if self.try_close_unknown_page():
                close_attempt += 1
                timeout = Timer(10, count=20).start()
            else:
                # entirely unknown page, click safe random area
                # 但 C_REWARD_1/C_REWARD_3 是为战斗结算界面准备的"安全空地"，
                # 在庭院上却正好压着底部功能栏的入口：
                #   C_REWARD_1 (606,603,325,87) 覆盖
                #     花合战 I_MAIN_GOTO_DAILY (779,612,51,67)  命中 28.9%
                #     任务   I_HOME_TSK        (764,608,66,56)  命中 34.7%
                #     商店   I_HOME_MALL       (654,620,51,55)  命中 10.7%
                #     ...合计约 54% 会戳进某个入口
                # 而页面判定失败很多时候只是上一屏的淡出动画还没播完
                # （取自 close_buff() 的缓存截图仍是面板打开状态，I_CHECK_MAIN 被挡住），
                # 这时乱戳就会跳进别的页面。见 log/error/1790735764858（page_daily ->
                # GameStuckError）、1791511322492、1791947984734（page_daily）以及
                # 2026-09-30 02:48 的 UI_UI_BACK_YELLOW 与 SAFE_RANDOM_CLICK 互相打架
                # 触发的 GameTooManyClickError。
                # 所以前几次先刷新截图等一等，给动画留时间，之后才戳。
                # 但在乱戳之前，先看是不是「点击屏幕继续 / 再次挑战」这种点一下就走的
                # 结算界面：它同样不属于任何 ui page，靠 random_click() 点不掉，
                # 会让启动阶段的 ui_get_current_page 直接判 GamePageUnknownError。
                if settle_attempt >= UNKNOWN_MAX_SETTLE_ATTEMPTS:
                    logger.warning(f'Unknown page still not recognized after {settle_attempt} settle clicks, give up')
                    break
                if self._click_settle_continue():
                    settle_attempt += 1
                    continue
                if stale_refresh < max_stale_refresh:
                    stale_refresh += 1
                    logger.info(f'Unknown page, refresh screen and wait ({stale_refresh}/{max_stale_refresh})')
                    self.screenshot()
                    sleep(0.4)
                    continue
                if unknown_click_attempt >= UNKNOWN_MAX_SAFE_CLICK_ATTEMPTS:
                    logger.warning(f'Unknown page still not recognized after {unknown_click_attempt} safe clicks, give up')
                    break
                logger.info('Unknown page, click a safe random area')
                self.click(random_click())
                unknown_click_attempt += 1
                sleep(random.uniform(*UNKNOWN_SAFE_CLICK_WAIT_RANGE))
            # wait to ui
            sleep(0.3)
            app_check()
            minicap_check()
            rotation_check()
        # Unknown page, need manual switching
        logger.warning("Unknown ui page")
        logger.attr("EMULATOR__SCREENSHOT_METHOD", self.config.script.device.screenshot_method)
        logger.attr("EMULATOR__CONTROL_METHOD", self.config.script.device.control_method)
        logger.warning("Starting from current page is not supported")
        logger.warning(f"Supported page: {[str(page) for page in self.ui_pages]}")
        logger.warning('Supported page: Any page with a "HOME" button on the upper-right')
        logger.critical("Please switch to a supported page before starting oas")
        raise GamePageUnknownError

    def _click_settle_continue(self) -> bool:
        """未知页面兜底：识别并点掉「点击屏幕继续 / 再次挑战」结算界面。

        ui_get_current_page 只认注册过的 ui page，战斗结算屏（贪食鬼结算、失败结算）
        不在列表里。启动实例时游戏若停在这里，原逻辑点 random_click() 的安全空地
        点不到"点击屏幕继续"，几秒后直接 GamePageUnknownError 强杀重启。

        :return: 命中并点过返回 True，调用方应 continue 重新识别页面
        """
        try:
            results = O_SETTLE_CONTINUE.detect_and_ocr(self.device.image)
        except Exception as e:
            logger.warning(f'结算界面 OCR 失败，跳过: {e}')
            return False
        text = ''.join(r.ocr_text for r in results)
        if not text:
            return False
        if '点击屏幕继续' in text or '点击继续' in text or '再次挑战' in text:
            logger.info(f'未知页面识别到结算界面，点击继续 ({text[:16]})')
            self.click(C_SETTLE_CONTINUE)
            wait = random.uniform(*UNKNOWN_SETTLE_WAIT_RANGE)
            logger.info(f'结算界面点击后等待 {wait:.2f}s 再重新识别页面')
            sleep(wait)
            return True
        return False

    def ui_button_interval_reset(self, button):
        """
        Reset interval of some button to avoid mistaken clicks

        Args:
            button (Button):
        """
        if getattr(button, 'name', None) and button.name in self.interval_timer:
            self.interval_timer[button.name].reset()

    def build_reverse_path_dict(self, destination: Page) -> dict[Page, list[Page]]:
        """
        构建从每个页面到目标页面的最短路径（反向 BFS）

        Returns:
            dict[Page, list[Page]] -> {start_page: [page1, ...destinationPage], ...}
        """
        paths = {destination: [destination]}
        queue = deque([destination])
        while queue:
            cur = queue.popleft()
            for page in self.ui_pages:
                if page not in paths and cur in page.links:
                    # page -> cur
                    paths[page] = [page] + paths[cur]
                    queue.append(page)
        return paths

    def build_reverse_paths(self, destination: Page) -> list[tuple[Page, list[Page]]]:
        """
        构建从每个页面到目标页面的最短路径（反向 BFS）
        路径从短到长排序

        Returns:
            [(start_page, [page1, ...destinationPage]), ...]
        """
        paths = self.build_reverse_path_dict(destination)
        # 转换成列表并按路径长度排序, 短到长
        sorted_paths = sorted(paths.items(), key=lambda kv: len(kv[1]))
        return sorted_paths

    def ui_goto_page(self, dest_page: Page, confirm_wait=0, skip_first_screenshot=True, timeout: int = 60) -> bool:
        """前往指定page, 自动调用获取当前页面方法, 其他参数同ui_goto
        """
        self.ui_get_current_page()
        return self.ui_goto(dest_page, confirm_wait, skip_first_screenshot, timeout)

    def ui_goto(self, destination: Page, confirm_wait=0, skip_first_screenshot=True, timeout: int = 60) -> bool:
        """
        Args:
            destination (Page):
            confirm_wait:
            skip_first_screenshot:
        :return: find destination page or timeout reached
        """
        logger.hr(f"UI goto {destination}")
        # 初始化
        timeout_timer = Timer(timeout).start()
        confirm_timer = Timer(confirm_wait, count=int(confirm_wait // 0.5)).start()
        close_unknown_timer = Timer(3).start()
        close_attempt = 0
        # 构建路径映射
        path_dict = self.build_reverse_path_dict(destination)

        found = False
        while not timeout_timer.reached():
            if found:
                confirm_timer.wait()
                return True
            confirm_timer.reset()
            path = path_dict.get(self.ui_current, None)
            # 找不到路径则重新获取页面重试
            if not path:
                self.ui_get_current_page(skip_first_screenshot)
                continue
            skip_first_screenshot = False
            logger.info(f"Current page: {self.ui_current}. Following shortest path:")
            show_paths: str = ' -> '.join([p.name for p in path])
            logger.info(f"{show_paths}")
            # 遍历路径
            found = self._execute_path(path, timeout_timer)
            if not found:
                if close_unknown_timer.reached_and_reset():
                    if close_attempt >= UNKNOWN_MAX_CLOSE_ATTEMPTS:
                        logger.warning(f'Cannot goto page[{destination}]: unknown-page close attempts exhausted')
                        return False
                    if self.try_close_unknown_page(skip_screenshot=False):
                        close_attempt += 1
                    self.ui_current = None
        else:
            logger.error(f'Cannot goto page[{destination}], timeout[{timeout}s] reached')
        return False

    def _close_blocking_confirm_dialog(self) -> bool:
        """未知页面上如果压着「取消 + 确定」的双按钮卷轴弹窗，先点掉它。

        目前处理两种：
          * 「确认退出组队面板吗？」—— 确定退组
          * 「是否邀请队友继续进行战斗？」/「是否继续加入战斗？」—— 确定继续打

        ⚠️ 不能用 self.ocr_appear()：BaseCor.filter() 在整串不匹配时会退化成
        「逐字命中」（为了兼容竖排文本），"确认退出组队面板吗？" 只因含一个
        "队"字就会被别的规则误判成命中。这里直接拿 OCR 原始文本做严格子串判断。
        """
        try:
            results = O_CONFIRM_EXIT.detect_and_ocr(self.device.image)
        except Exception as e:
            logger.warning(f'OCR 失败，跳过确认弹窗判定: {e}')
            return False
        text = ''.join(r.ocr_text for r in results).replace(' ', '')
        # 「是否邀请队友继续进行战斗？」「是否继续加入战斗？」—— 同样是「取消 + 确定」
        # 的卷轴弹窗，确定在**右边金色**那个，坐标与「确认退出组队面板吗？」的确定完全
        # 重合（实测 roi_front(664,407,180,72) 正中落在金色确定上），所以共用落点。
        #
        # 这个弹窗原先没有任何人处理：2026-10-31 21:58（log/error/1793455120510）任务
        # 被 GameStuckError 强杀后重启，游戏恢复在这个弹窗上，ui_get_current_page()
        # 认不出页面 → 进 try_close_unknown_page() → 这里把标题读出来了却只比对
        # 「确认退出」，于是每 0.8 秒空读一次、18 轮后放弃 → Unknown ui page →
        # Game page unknown，整个任务直接失败。所以必须在这里点掉它。
        if ('邀请队友' in text and '继续' in text) or ('加入' in text and '继续' in text):
            logger.warning(f'Invite-continue dialog on unknown page: {text}, click OK')
            self.click(C_CONFIRM_EXIT_OK)
            wait = random.uniform(*UNKNOWN_CONFIRM_WAIT_RANGE)
            logger.info(f'未知页面确认弹窗点击后等待 {wait:.2f}s')
            sleep(wait)
            return True
        if '确认退出' not in text:
            return False
        logger.warning(f'Blocking confirm dialog on unknown page: {text}, click OK')
        self.click(C_CONFIRM_EXIT_OK)
        wait = random.uniform(*UNKNOWN_CONFIRM_WAIT_RANGE)
        logger.info(f'未知页面确认弹窗点击后等待 {wait:.2f}s')
        sleep(wait)
        return True

    def try_close_unknown_page(self, skip_screenshot: bool = True):
        """
        尝试关闭未知界面
        :return: 执行了关闭返回True, 否则False
        """
        self.maybe_screenshot(skip_screenshot)
        # 先处理挡在页面上的模态确认弹窗，不然下面的返回键全是无效点击
        if self._close_blocking_confirm_dialog():
            return True
        timer = Timer(None).start()
        for close in self.ui_close:
            if self.appear(close):
                self.click(close)
                wait = random.uniform(*UNKNOWN_CLOSE_WAIT_RANGE)
                logger.warning('Trying to switch to supported page')
                logger.info(f'[{timer.current():.1f}s]Click {close} on {self.ui_current} success')
                logger.info(f'未知页面关闭按钮点击后等待 {wait:.2f}s')
                sleep(wait)
                return True
        return False

    def _execute_path(self, path: list, timeout_timer):
        """
        执行路径
        :param path: currentPage,page1,page2,...,destinationPage
        :param timeout_timer: 超时定时器
        :return: currentPage==destinationPage
        """
        for i, current_page in enumerate(path):
            if timeout_timer.reached():
                return False
            # 当前页不等于路径中对应页, 尝试下一页
            if self.ui_current != current_page:
                continue
            self.run_additional(current_page, interval=0.6, skip_first_screenshot=False)
            # 如果已经是最后一页，不再跳转
            if i == len(path) - 1:
                if len(path) == 1:
                    logger.info(f'Page arrived {current_page}')
                break
            next_page = path[i + 1]
            logger.info(f'Page switch: {current_page} -> {next_page}')
            # 获取页面跳转操作
            button = current_page.links.get(next_page)
            if not button:
                logger.warning(f"No link from {current_page} to {next_page}")
                continue
            # 跳转页面
            max_wait_timer = Timer(6).start()
            logger.info(f'Wait appear and operate {button} on {current_page}')
            max_attempts_per_button = 3  # 每个按钮最多尝试 3 次
            attempts_list = [0] * len(button) if isinstance(button, list) else None
            operated = False
            while not max_wait_timer.reached():
                if timeout_timer.reached():
                    return False
                if isinstance(button, list):
                    for idx, btn in enumerate(button):
                        click_interval = 2.5 if attempts_list[idx] >= max_attempts_per_button else 0.8
                        if self.appear_then_operate(btn, interval=click_interval, skip_first_screenshot=False):
                            attempts_list[idx] += 1
                            operated = True
                            break
                elif self.appear_then_operate(button, interval=0.8, skip_first_screenshot=False):
                    operated = True
                if operated:
                    break
            if not operated:
                logger.warning(f'Failed recognize {button} on {current_page}')
                # 同一页面可能有多个入口、指向不同目标 —— 经典樱花庭院与水墨新版庭院
                # 并存时就是这样：旧庭院要「庭院 -> 探索 -> 御魂」，新庭院底部直接有
                # 「御魂」按钮。反向 BFS 只给一条最短路径，旧庭院就会一直卡在那个
                # 认不出来的「御魂」按钮上（2026-11-11 09:17 实测 60 秒 Cannot goto）。
                # 所以这里兜底：在本页找另一条**确实通往目标**的出口，点它并让上层重算路径。
                if self._operate_alternate_link(current_page, next_page, path[-1]):
                    self.ui_current = None
                    return False
                self.ui_get_current_page(skip_first_screenshot=False)
                # 当前页面不是对应路径的页面, 则尝试下一个页面
                if self.ui_current != current_page:
                    continue
            max_wait_timer.reset()
            while not max_wait_timer.reached():
                if timeout_timer.reached():
                    return False
                if self.ui_wait_until_appear(next_page, timeout=2.5, skip_first_screenshot=False):
                    logger.info(f'[{max_wait_timer.current():.1f}s]Page arrived {next_page}')
                    self.ui_current = next_page
                    break
            else:
                # 重新获取当前页
                self.ui_get_current_page(skip_first_screenshot=False)
        return self.ui_current == path[-1]

    def _operate_alternate_link(self, page: Page, exclude: Page, destination: Page) -> bool:
        """本页通往目标的常规入口认不出来时，改试本页其他「确实也能走到目标」的出口。

        两条约束，缺一不可：
        1. 只考虑 `dest in build_reverse_path_dict(destination)` 的出口 —— 走不到目标
           的一个都不碰，避免在庭院上乱戳进商店/好友这类页面。
        2. 按「dest 到目标还要几跳」从短到长试 —— 否则经典樱花庭院要回御魂时，
           会先命中同样能绕回御魂的「町中」按钮（0.975，比探索标签还高），
           点进去就跑到町中去了。用跳数排序后：新庭院走 1 跳的「御魂」按钮，
           旧庭院 1 跳点不到、自然落到 2 跳的「探索」，各走各的路。
        模板不命中就跳过，不会产生多余的点击。
        """
        try:
            reachable = self.build_reverse_path_dict(destination)
        except Exception as e:
            logger.warning(f'备选入口计算失败: {e}')
            return False
        candidates = [(len(reachable[dest]), dest, btn)
                      for dest, btn in page.links.items()
                      if dest != exclude and dest in reachable]
        candidates.sort(key=lambda x: x[0])
        for hops, dest, btn in candidates:
            buttons = btn if isinstance(btn, list) else [btn]
            for b in buttons:
                if self.appear_then_operate(b, interval=0.4, skip_first_screenshot=False):
                    logger.info(f'入口 {b} 可用，改走 {dest}（{hops} 跳到 {destination}，'
                                f'绕开认不出的 {exclude}）')
                    return True
        return False

    def run_additional(self, page: Page, interval: float = None, skip_first_screenshot: bool = True):
        """执行页面附加操作"""
        if not page.additional:
            return
        for btn in page.additional:
            # 支持反向条件操作: [条件元素, 操作元素, True]。不出现条件图片时点击另一个区域。
            if isinstance(btn, list) and len(btn) == 3 and btn[2] is True:
                condition, action, invert = btn
                self.maybe_screenshot(skip_first_screenshot)
                if not self.appear(condition):
                    if self.appear_then_operate(action, interval=interval, skip_first_screenshot=False):
                        logger.info(f'Page {page} additional invert conditional not {condition} -> {action} executed')
                        skip_first_screenshot = False
            # 支持复合条件操作: [条件元素, 操作元素]。出现条件图片时点击另一个区域。
            elif isinstance(btn, list) and len(btn) == 2:
                condition, action = btn
                self.maybe_screenshot(skip_first_screenshot)
                if self.appear(condition):
                    if self.appear_then_operate(action, interval=interval, skip_first_screenshot=False):
                        logger.info(f'Page {page} additional conditional {condition} -> {action} executed')
                        skip_first_screenshot = False
            elif self.appear_then_operate(btn, interval=interval, skip_first_screenshot=skip_first_screenshot):
                logger.info(f'Page {page} additional {btn} clicked')
                skip_first_screenshot = False

    def appear_then_operate(self, target: RuleList | RuleImage | RuleGif | RuleOcr | RuleClick,
                            interval: float = None, skip_first_screenshot: bool = True):
        """
        出现对应目标执行操作(点击图像, 滑动列表至array第一个元素并点击, 点击OCR, 点击)
        :param target: 目标
        :param interval: 间隔
        :param skip_first_screenshot: 是否跳过首次截图
        :return: 是否成功操作
        """
        self.maybe_screenshot(skip_first_screenshot)
        operated = False
        if isinstance(target, RuleList):
            operated = self.list_appear_click(target, interval=interval)
        elif isinstance(target, (RuleImage, RuleGif)):
            operated = self.appear_then_click(target, interval=interval)
        elif isinstance(target, RuleOcr):
            operated = self.ocr_appear_click(target, interval=interval)
        elif isinstance(target, RuleClick):
            operated = self.click(target, interval=interval)
        return operated


if __name__ == '__main__':
    from module.config.config import Config
    from module.device.device import Device
    from tasks.GameUi.page import page_guild

    c = Config('oas1')
    d = Device(c)
    game = GameUi(config=c, device=d)
    for i in range(10):
        game.ui_get_current_page()
        game.ui_goto(page_guild)
        game.ui_get_current_page()
        game.ui_goto(page_main)

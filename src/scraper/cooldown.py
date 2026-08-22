"""自适应冷却状态机 — code-37 指数退避 + 无人值守稳定化。

纯标准库实现（不依赖 playwright），web / api 两个 scraper 共用，
可直接单测。
"""

from __future__ import annotations

from dataclasses import dataclass, field


@dataclass
class CooldownState:
    """code-37 指数退避冷却状态机。

    用法（每次 search() 运行创建一个）:
        cooldown = CooldownState(base_sec=45, cap_sec=600,
                                 max_failures=6, reset_after=3)
        page_data = fetch(...)
        if page_data is None:
            wait = cooldown.on_failure()      # 45 → 90 → 180 → 360 → 600
            if cooldown.maxed_out:
                return graceful_stop()        # 冷却耗尽 → 优雅停止/重跑
            time.sleep(wait); page_data = fetch(...)   # 单次重试
        else:
            cooldown.on_success()             # 连续成功 reset_after 页后重置
    """

    base_sec: float = 45.0
    cap_sec: float = 600.0
    max_failures: int = 6          # 连续失败达到该次数 → maxed_out（优雅停止）

    _failures: int = field(default=0, init=False)

    def wait_for_failure(self, n: int) -> float:
        """第 n 次失败（从 1 起）应等待的秒数：base × 2^(n-1)，封顶 cap。"""
        if n <= 0:
            return 0.0
        return min(self.base_sec * (2 ** (n - 1)), self.cap_sec)

    def on_failure(self) -> float:
        """记录一次失败，返回本次应等待的秒数（指数递增）。"""
        self._failures += 1
        return self.wait_for_failure(self._failures)

    def on_success(self) -> None:
        """记录一次成功；任何成功都重置退避。

        Each failure is followed by a real cooldown wait — a success
        right after means the risk window passed.  Resetting on any
        success (not just consecutive pages) keeps "fail-then-retry-
        succeeds" alternating pages from accumulating failures and
        wrongly tripping maxed_out.
        """
        self._failures = 0

    def reset(self) -> None:
        """立即重置（如代理轮换换了 IP 后）。"""
        self._failures = 0

    @property
    def failures(self) -> int:
        return self._failures

    @property
    def maxed_out(self) -> bool:
        """连续失败次数达上限 → 调用方应优雅停止（不再等待）。"""
        return self._failures >= self.max_failures

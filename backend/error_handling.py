"""
Robust error handling and retry logic for AI pipeline operations.
Provides automatic retry with exponential backoff, timeout handling, and circuit breaker pattern.
"""

import asyncio
import logging
from enum import Enum
from typing import Any, Awaitable, Callable, Optional

logger = logging.getLogger(__name__)


class RetryStrategy(Enum):
    """Retry strategy options."""
    EXPONENTIAL = "exponential"  # Base * multiplier^attempt
    LINEAR = "linear"  # Base * attempt
    FIXED = "fixed"  # Always the same delay


class RetryConfig:
    """Configuration for retry behavior."""

    def __init__(
        self,
        max_attempts: int = 3,
        base_delay: float = 1.0,
        max_delay: float = 60.0,
        multiplier: float = 2.0,
        strategy: RetryStrategy = RetryStrategy.EXPONENTIAL,
        timeout: float = 300.0,
        retriable_exceptions: tuple = (Exception,),
    ):
        self.max_attempts = max(1, max_attempts)
        self.base_delay = max(0.1, base_delay)
        self.max_delay = max(base_delay, max_delay)
        self.multiplier = max(1.0, multiplier)
        self.strategy = strategy
        self.timeout = max(1.0, timeout)
        self.retriable_exceptions = retriable_exceptions


class RobustExecutor:
    """Executes operations with automatic retry and timeout handling."""

    def __init__(self, config: Optional[RetryConfig] = None):
        self.config = config or RetryConfig()

    async def execute_async(
        self,
        operation: Callable[[], Awaitable[Any]],
        operation_name: str = "operation",
        on_retry: Optional[Callable[[int, Exception], None]] = None,
    ) -> Any:
        """
        Execute async operation with retry and timeout.

        Args:
            operation: Async callable to execute
            operation_name: Name for logging
            on_retry: Callback when retry occurs

        Returns:
            Result of operation

        Raises:
            TimeoutError: If operation exceeds timeout
            Exception: If all retries exhausted
        """
        last_error = None

        for attempt in range(1, self.config.max_attempts + 1):
            try:
                logger.info(
                    f"Executing {operation_name} (attempt {attempt}/{self.config.max_attempts})"
                )

                result = await asyncio.wait_for(operation(), timeout=self.config.timeout)
                logger.info(f"✓ {operation_name} succeeded")
                return result

            except asyncio.TimeoutError as error:
                last_error = error
                logger.warning(
                    f"⏱️ {operation_name} timed out after {self.config.timeout}s "
                    f"(attempt {attempt}/{self.config.max_attempts})"
                )
                if on_retry:
                    on_retry(attempt, error)

            except self.config.retriable_exceptions as error:
                last_error = error
                logger.warning(
                    f"⚠️ {operation_name} failed: {str(error)[:200]} "
                    f"(attempt {attempt}/{self.config.max_attempts})"
                )
                if on_retry:
                    on_retry(attempt, error)

            if attempt < self.config.max_attempts:
                delay = self._calculate_delay(attempt)
                logger.info(f"Retrying in {delay:.1f}s...")
                await asyncio.sleep(delay)
            else:
                break

        # All retries exhausted
        raise RuntimeError(
            f"{operation_name} failed after {self.config.max_attempts} attempts: {str(last_error)}"
        )

    def execute(
        self,
        operation: Callable[[], Any],
        operation_name: str = "operation",
    ) -> Any:
        """Synchronous wrapper for execute_async."""
        async def wrapped_operation():
            return await asyncio.to_thread(operation)

        return asyncio.run(self.execute_async(
            wrapped_operation,
            operation_name,
        ))

    def _calculate_delay(self, attempt: int) -> float:
        """Calculate delay based on strategy."""
        if self.config.strategy == RetryStrategy.EXPONENTIAL:
            delay = self.config.base_delay * (self.config.multiplier ** (attempt - 1))
        elif self.config.strategy == RetryStrategy.LINEAR:
            delay = self.config.base_delay * attempt
        else:  # FIXED
            delay = self.config.base_delay

        return min(delay, self.config.max_delay)


class CircuitBreaker:
    """Prevents cascading failures by stopping requests when error threshold is reached."""

    class State(Enum):
        CLOSED = "closed"  # Normal operation
        OPEN = "open"  # Rejecting requests
        HALF_OPEN = "half_open"  # Testing recovery

    def __init__(
        self,
        failure_threshold: int = 5,
        recovery_timeout: float = 60.0,
        name: str = "circuit",
    ):
        self.failure_threshold = failure_threshold
        self.recovery_timeout = recovery_timeout
        self.name = name
        self.state = self.State.CLOSED
        self.failure_count = 0
        self.last_failure_time = None

    async def execute(
        self,
        operation: Callable[[], Awaitable[Any]],
    ) -> Any:
        """Execute operation with circuit breaker protection."""
        if self.state == self.State.OPEN:
            if self._should_attempt_recovery():
                self.state = self.State.HALF_OPEN
                logger.info(f"🔄 Circuit '{self.name}' entering HALF_OPEN state")
            else:
                raise RuntimeError(f"Circuit '{self.name}' is OPEN. Service unavailable.")

        try:
            result = await operation()
            self._on_success()
            return result

        except Exception as error:
            self._on_failure()
            raise

    def _on_success(self):
        """Handle successful operation."""
        if self.state == self.State.HALF_OPEN:
            self.state = self.State.CLOSED
            self.failure_count = 0
            logger.info(f"✓ Circuit '{self.name}' recovered to CLOSED state")

    def _on_failure(self):
        """Handle failed operation."""
        self.failure_count += 1
        self.last_failure_time = asyncio.get_event_loop().time()

        if self.failure_count >= self.failure_threshold:
            self.state = self.State.OPEN
            logger.error(
                f"⛔ Circuit '{self.name}' opened after {self.failure_count} failures"
            )

    def _should_attempt_recovery(self) -> bool:
        """Check if enough time has passed to attempt recovery."""
        if not self.last_failure_time:
            return True
        elapsed = asyncio.get_event_loop().time() - self.last_failure_time
        return elapsed >= self.recovery_timeout


# Common configurations for AI operations
GEMINI_RETRY_CONFIG = RetryConfig(
    max_attempts=3,
    base_delay=2.0,
    max_delay=30.0,
    multiplier=2.0,
    timeout=120.0,
    retriable_exceptions=(
        TimeoutError,
        asyncio.TimeoutError,
        Exception,  # Catches API errors
    ),
)

TRANSCRIPTION_RETRY_CONFIG = RetryConfig(
    max_attempts=2,
    base_delay=5.0,
    max_delay=60.0,
    multiplier=1.5,
    timeout=600.0,
    retriable_exceptions=(
        TimeoutError,
        asyncio.TimeoutError,
        Exception,
    ),
)

DATABASE_RETRY_CONFIG = RetryConfig(
    max_attempts=5,
    base_delay=0.5,
    max_delay=10.0,
    multiplier=1.5,
    timeout=30.0,
    retriable_exceptions=(
        Exception,  # Database errors
    ),
)

import logging, os, threading, time
from typing import List, Optional
from queue import Queue, Empty, Full
log = logging.getLogger(__name__)

def _consume_zlan_greeting(sock, expected: bytes, timeout: float, auto: bool = False) -> bool:
    """Recognize a configured unsolicited greeting only on a new TCP socket.

    No request has been sent yet. In auto mode accept a six-byte unsolicited
    registration, whose value can differ by device. Explicit mode matches exact
    configured bytes. Never flush a transaction response; subsequent Modbus
    replies must still validate. A silent standard server is left untouched.
    """
    import select
    import socket
    if not expected:
        return False
    deadline = time.monotonic() + max(0.2, timeout)
    received = b''
    while len(received) < len(expected):
        remaining = deadline - time.monotonic()
        if remaining <= 0 or not select.select([sock], [], [], max(0, remaining))[0]:
            if received:
                raise TimeoutError(f'ZLAN 連線初始資料不完整: {received.hex()}')
            return False
        # Peek before consuming, so unexpected bytes are not silently dropped.
        chunk = sock.recv(len(expected) - len(received), socket.MSG_PEEK)
        if not chunk:
            raise ConnectionError('ZLAN 在連線初始化時關閉 TCP')
        if not auto and not expected.startswith(received + chunk):
            raise RuntimeError(f'ZLAN 未預期的連線初始資料: {(received + chunk).hex()}，預期 {expected.hex()}')
        received += sock.recv(len(chunk))
    if auto:
        log.info('[ZLAN] 新連線主動送出 6-byte 註冊資料: %s', received.hex())
    return True


class Zlan6042Tcp:
    """
    ZLAN6042 Modbus TCP 客戶端：讀 DI1~DI3 + 寫 DO1~DO4。

    參數：
      host              設備 IP
      port              Modbus TCP port（標準 502；模擬伺服器 5020）
      unit_id           站號（與設備"高級參數"一致，預設 1）
      timeout           連線逾時秒
      start_address     DI 起始位址（0起始 → 0；1起始 → 1）
      invert_low_active DI 低有效翻轉（bit=1 表示低電平時設 True）
      retries / retry_delay  讀失敗重試次數與間隔
    """

    def __init__(
        self,
        host: str,
        port: int = 502,
        unit_id: int = 1,
        timeout: float = 0.8,
        start_address: int = 0,
        invert_low_active: bool = True,
        retries: int = 1,
        retry_delay: float = 0.2,
    ) -> None:
        self.host        = host
        self.port        = port
        self.unit_id     = unit_id
        self.timeout     = timeout
        self.start       = start_address
        self.invert      = invert_low_active
        self.retries     = max(0, retries)
        self.retry_delay = max(0.0, retry_delay)
        self._client     = None
        self._lock       = threading.Lock()

    # ── 連線管理 ──────────────────────────────────────────────────
    def connect(self) -> bool:
        try:
            from pymodbus.client import ModbusTcpClient
        except ImportError:
            from pymodbus.client.sync import ModbusTcpClient  # type: ignore
        if self._client is None:
            self._client = ModbusTcpClient(
                host=self.host, port=self.port, timeout=self.timeout, retries=0
            )
        if getattr(self._client, 'connected', False):
            return True
        if not self._client.connect():
            return False
        try:
            # auto: six-byte unsolicited registration, independent of device ID.
            # Explicit hex keeps strict matching; empty disables registration.
            greeting_hex = os.environ.get('TM_ZLAN_TCP_GREETING_HEX', 'auto')
            greeting = b'\x00' * 6 if greeting_hex == 'auto' else bytes.fromhex(greeting_hex)
            if len(greeting) > 64:
                raise ValueError('TM_ZLAN_TCP_GREETING_HEX 最多 64 bytes')
            if _consume_zlan_greeting(self._client.socket, greeting, self.timeout, auto=greeting_hex == 'auto'):
                log.info('[ZLAN] 已處理連線初始資料，開始 Modbus 通訊（須驗證有效回覆）')
            return True
        except Exception:
            self.close()
            raise

    def close(self) -> None:
        if self._client is not None:
            try:
                self._client.close()
            finally:
                self._client = None

    def _ensure_connected(self) -> None:
        if self._client is None or not getattr(self._client, 'connected', False):
            if not self.connect():
                raise ConnectionError(f'無法連線至 {self.host}:{self.port}')

    def __enter__(self):
        if not self.connect():
            raise ConnectionError(f'無法連線至 {self.host}:{self.port}')
        return self

    def __exit__(self, *_):
        self.close()
        return False

    # ── 讀 DI ─────────────────────────────────────────────────────
    def _modbus_call(self, name, **kwargs):
        # Select API keyword by signature; never retry a write after TypeError.
        import inspect
        method = getattr(self._client, name)
        params = inspect.signature(method).parameters
        key = 'device_id' if 'device_id' in params else ('slave' if 'slave' in params else 'unit')
        return method(**kwargs, **{key: self.unit_id})

    def _read_di_raw_once(self) -> List[bool]:
        rr = self._modbus_call('read_discrete_inputs', address=self.start, count=3)
        if hasattr(rr, 'isError') and not rr.isError():
            return list(rr.bits[:3])
        rr2 = self._modbus_call('read_coils', address=self.start, count=3)
        if hasattr(rr2, 'isError') and not rr2.isError():
            return list(rr2.bits[:3])
        raise RuntimeError(f'讀DI失敗 start={self.start} slave={self.unit_id}: FC02={rr}; FC01={rr2}')

    def read_di1_3_raw(self) -> List[bool]:
        """讀 DI1~DI3；connect + read 視為同一個可重試 transaction。

        Production hotfix：舊版在第一次 _ensure_connected() 失敗時會直接拋出，
        內部 retries 根本不會生效；現在每一次 attempt 都重新確保連線，
        並在失敗後關閉 socket，下一 attempt 再重新連線。
        """
        with self._lock:
            last_exc: Optional[Exception] = None
            total_attempts = self.retries + 1
            transaction_t0 = time.monotonic()
            for attempt in range(total_attempts):
                attempt_t0 = time.monotonic()
                try:
                    self._ensure_connected()
                    value = self._read_di_raw_once()
                    if attempt > 0:
                        log.warning(
                            '[ZLAN] DI transaction recovered attempt=%d/%d total=%.1fms',
                            attempt + 1, total_attempts,
                            (time.monotonic() - transaction_t0) * 1000.0,
                        )
                    return value
                except Exception as e:
                    last_exc = e
                    log.debug(
                        '[ZLAN] DI transaction attempt failed %d/%d elapsed=%.1fms: %s',
                        attempt + 1, total_attempts,
                        (time.monotonic() - attempt_t0) * 1000.0, e,
                    )
                    try:
                        self.close()
                    except Exception:
                        pass
                    if attempt < self.retries:
                        time.sleep(self.retry_delay)
            raise last_exc  # type: ignore

    def read_di1_3_level(self) -> List[str]:
        raw = self.read_di1_3_raw()
        def to_level(b: bool) -> str:
            return 'High' if ((not b) if self.invert else b) else 'Low'
        return [to_level(b) for b in raw]

    # ── 寫 DO ─────────────────────────────────────────────────────
    def _write_do_once_unlocked(self, channel: int, on: bool) -> None:
        if not (1 <= channel <= 4):
            raise ValueError('channel 取值範圍 1~4')
        addr = 16 + (channel - 1)   # DO1=16, DO2=17, DO3=18, DO4=19
        self._ensure_connected()
        wr = self._modbus_call('write_coil', address=addr, value=on)
        if wr is None or not hasattr(wr, 'isError') or wr.isError():
            raise RuntimeError(
                f'寫DO失敗 channel={channel} addr={addr} slave={self.unit_id} response={wr!r} detail={wr} exception_code={getattr(wr, "exception_code", None)}')

    def write_do(self, channel: int, on: bool) -> None:
        """寫入 DO，失敗時自動重新連線重試。"""
        if not (1 <= channel <= 4):
            raise ValueError('channel 取值範圍 1~4')
        with self._lock:
            last_exc: Optional[Exception] = None
            for attempt in range(self.retries + 1):
                try:
                    self._write_do_once_unlocked(channel, on)
                    return
                except Exception as e:
                    last_exc = e
                    try:
                        self.close()
                    except Exception:
                        pass
                    if attempt < self.retries:
                        time.sleep(self.retry_delay)
                        try:
                            self.connect()
                        except Exception:
                            pass
            raise last_exc  # type: ignore

    def force_do_off(self, channel: int, retries: int = 3, delay_sec: float = 0.08) -> bool:
        """盡力把指定 DO 關閉；用於避免通訊中斷後 DO 卡在 ON。"""
        ok = False
        last_exc: Optional[Exception] = None
        for attempt in range(max(1, retries)):
            try:
                self.write_do(channel, False)
                ok = True
                break
            except Exception as e:
                last_exc = e
                time.sleep(delay_sec)
        if not ok:
            log.warning(f'[ZLAN] DO{channel} OFF 重試失敗: {last_exc}')
        return ok

    def all_do_off(self, channels: Optional[List[int]] = None) -> List[str]:
        errors = []
        # One bounded write transaction per channel; write_do already retries.
        for ch in (channels or [1, 2, 3, 4]):
            try:
                self.write_do(int(ch), False)
            except Exception as exc:
                errors.append(str(exc))
                log.warning('[ZLAN] DO%s OFF 未確認: %s', ch, exc)
        return errors

    def pulse_do(self, channel: int, duration_ms: float = 500) -> None:
        """閉合 DO → 等待 duration_ms → 斷開；finally 會強制 OFF，避免 NG/OK 卡住。"""
        try:
            self.write_do(channel, True)
            time.sleep(max(0.0, duration_ms) / 1000.0)
        finally:
            if not self.force_do_off(channel, retries=5):
                raise RuntimeError(f'DO{channel} OFF 未確認，請檢查設備輸出狀態')




class WorkflowIO:
    """One background owner for Modbus I/O. Never replay a pulse on reconnect."""
    def __init__(self, client, start_di=1, pass_do=1, fail_do=2, pulse_ms=300, fail_seconds=0):
        if start_di not in (1, 2, 3) or pass_do == fail_do or not all(1 <= x <= 4 for x in (pass_do, fail_do)):
            raise ValueError('Invalid workflow DI/DO assignment')
        if not 50 <= pulse_ms <= 2000:
            raise ValueError('Pulse duration must be between 50 and 2000 ms')
        self.client = client
        self.index = start_di - 1
        self.channels = {'PASS': pass_do, 'FAIL': fail_do}
        self.pulse_ms = pulse_ms
        self.fail_ms = max(pulse_ms, round(fail_seconds * 1000))
        self.lock = threading.Lock()
        self.stop = threading.Event()
        self.pending = Queue(maxsize=4)
        self.armed = False
        self.edge_at = None
        self.last_error = ''
        self.last_read = None
        self.inputs = None
        self.last_edge = None
        self.last_start = None
        self.last_output = None
        self.worker = threading.Thread(target=self.run, daemon=True, name='workflow-zlan')
        self.worker.start()

    def consume_start(self):
        with self.lock:
            edge, self.edge_at = self.edge_at, None
        return edge is not None and time.monotonic() - edge <= 1

    def start_accepted(self):
        with self.lock:
            self.last_start = time.time()

    def status(self):
        with self.lock:
            return dict(connected=self.last_read is not None and self.inputs is not None
                        and time.monotonic() - self.last_read < 3,
                        inputs=self.inputs, start_di=self.index + 1, pass_do=self.channels['PASS'],
                        fail_do=self.channels['FAIL'], last_edge=self.last_edge,
                        last_start=self.last_start, last_output=self.last_output, error=self.last_error)

    def result(self, verdict):
        channel = self.channels[verdict]
        try:
            self.pending.put_nowait((verdict, channel, time.monotonic()))
        except Full:
            self._output_status(verdict, channel, False, '輸出佇列已滿')

    def _output_status(self, verdict, channel, ok, error=''):
        with self.lock:
            self.last_output = dict(verdict=verdict, channel=channel, ok=ok,
                                    error=error, at=time.time())

    def _pulse(self, verdict, channel):
        ms = self.fail_ms if verdict == 'FAIL' else self.pulse_ms
        if ms == self.pulse_ms or not hasattr(self.client, 'force_do_off'):
            return self.client.pulse_do(channel, ms)
        try:
            self.client.write_do(channel, True)
            deadline = time.monotonic() + ms / 1000
            # Keep the link fresh without accepting a second cycle during output.
            while deadline - time.monotonic() > 2 and not self.stop.wait(1):
                inputs = [bool(v) != self.client.invert for v in self.client.read_di1_3_raw()]
                with self.lock:
                    self.inputs = inputs
                    self.last_read = time.monotonic()
            self.stop.wait(max(0, deadline - time.monotonic()))
        finally:
            if not self.client.force_do_off(channel, retries=5):
                raise RuntimeError(f'DO{channel} OFF 未確認，請檢查設備輸出狀態')

    def run(self):
        try:
            while not self.stop.is_set():
                try:
                    try:
                        pending = self.pending.get_nowait()
                    except Empty:
                        pending = None
                    if pending is not None:
                        verdict, channel, queued_at = pending
                        try:
                            if time.monotonic() - queued_at > 3:
                                raise TimeoutError('輸出已逾時')
                            self._pulse(verdict, channel)
                        except Exception as exc:
                            self._output_status(verdict, channel, False, str(exc))
                            raise
                        self._output_status(verdict, channel, True)
                    inputs = [bool(value) != self.client.invert for value in self.client.read_di1_3_raw()]
                    high = inputs[self.index]
                    with self.lock:
                        self.inputs = inputs
                        self.last_read = time.monotonic()
                        if high and self.armed:
                            self.edge_at = time.monotonic()
                            self.last_edge = time.time()
                        self.armed = not high
                        self.last_error = ''
                except Exception as exc:
                    with self.lock:
                        self.armed = False
                        self.edge_at = None
                        self.inputs = None
                        self.last_error = str(exc)
                    log.warning('ZLAN workflow communication failed: %s', exc)
                self.stop.wait(.1)
        finally:
            self.client.close()

    def close(self):
        self.stop.set()
        self.worker.join(timeout=3)


class TriggerIO(WorkflowIO):
    """Single-shot or sequential DI cycle or change-only continuous output. No visual cycle."""
    def __init__(self, client, device, mode, seconds):
        self.mode = mode
        self.seconds = seconds
        self.phase = 'IDLE'
        self.sequence = 0
        self.dropped = 0
        self.previous = None
        self.sent_at = 0
        self.generation = 0
        self.initial = True
        super().__init__(client, device['start_di'], device['pass_do'], device['fail_do'], device['pulse_ms'], device.get('fail_seconds', 0))

    def status(self):
        data = super().status()
        with self.lock:
            return dict(data, trigger=self.mode, phase=self.phase, dropped=self.dropped,
                        sequence=self.sequence, armed=self.armed)

    def reset_input(self):
        with self.lock:
            self.generation += 1
            self.armed = self.initial = False
            self.phase = 'IDLE'
            self.previous = self.inputs = self.edge_at = None

    def sample(self, inputs):
        high = inputs[self.index]
        with self.lock:
            self.last_read = time.monotonic()
            self.inputs = inputs
            self.last_error = ''
            if self.mode in ('polling', 'sequence') and high and (self.armed or self.initial):
                self.last_edge = time.time()
                if self.phase == 'IDLE':
                    self.phase = 'PENDING'
                    self.sequence += 1
                    self.edge_at = self.last_read
                else:
                    self.dropped += 1
            self.initial = False
            self.armed = not high

    def claim(self):
        with self.lock:
            if self.inputs is None or time.monotonic()-self.last_read > 1:
                return None
            if self.mode in ('polling', 'sequence'):
                if self.phase != 'PENDING':
                    return None
                if time.monotonic()-self.edge_at > 1 and not self.inputs[self.index]:
                    self.phase = 'IDLE'
                    self.dropped += 1
                    return None
                self.phase = 'BUSY'
                self.last_start = time.time()
            return self.generation

    def submit(self, token, passed):
        verdict = 'PASS' if passed else 'FAIL'
        with self.lock:
            now = time.monotonic()
            if token != self.generation or self.stop.is_set() or self.inputs is None:
                return
            if self.mode == 'free':
                if self.phase != 'IDLE' or (self.previous == verdict and
                        (not self.seconds or now-self.sent_at < self.seconds)):
                    return
            elif self.phase != 'BUSY':
                return
            self.phase = 'OUTPUT'
            self.pending.put_nowait((token, verdict, now))
            return True

    def run(self):
        try:
            while not self.stop.is_set():
                try:
                    try:
                        token, verdict, queued = self.pending.get_nowait()
                    except Empty:
                        verdict = None
                    if verdict:
                        with self.lock:
                            if token != self.generation or self.stop.is_set():
                                continue
                        channel = self.channels[verdict]
                        try:
                            if time.monotonic()-queued > 1:
                                raise TimeoutError('Output expired')
                            self._pulse(verdict, channel)
                        except Exception as exc:
                            self._output_status(verdict, channel, False, str(exc))
                            raise
                        self._output_status(verdict, channel, True)
                        with self.lock:
                            if token == self.generation:
                                self.previous, self.sent_at = verdict, time.monotonic()
                                self.phase = 'IDLE'
                    self.sample([bool(x) != self.client.invert for x in self.client.read_di1_3_raw()])
                except Exception as exc:
                    self.reset_input()
                    with self.lock:
                        self.last_error = str(exc)
                    self.stop.wait(.3)
                self.stop.wait(.05)
        finally:
            self.client.close()

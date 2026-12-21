"""Systemd entry point for SmartCam; leaves the installed application untouched."""
import signal
import time


def install_startup_retry(edge, sleep=time.sleep):
    original = edge.start

    def first_start():
        # Retry only the server's initial start, never operator requests.
        edge.start = original
        for attempt in range(1, 7):
            result = original()
            if result.get('success'):
                # start() only launches a thread; it does not confirm camera readiness.
                for _ in range(30):
                    if edge.status().get('frame_fresh'):
                        return result
                    if not edge.thread or not edge.thread.is_alive():
                        break
                    sleep(.5)
                if edge.thread and edge.thread.is_alive():
                    print('[VisionEdge boot] camera thread still starting; no duplicate start', flush=True)
                    return result
                result = {'success': False, 'error': edge.status().get('error') or 'camera thread exited'}
            print('[VisionEdge boot] camera attempt %s/6: %s' %
                  (attempt, result.get('error', 'unknown error')), flush=True)
            if attempt < 6:
                sleep(5)
        # Keep Web UI available so the operator can diagnose/retry.
        return result

    if edge.cfg.auto_start:
        edge.start = first_start


def terminate(signum, frame):
    signal.signal(signal.SIGTERM, signal.SIG_IGN)
    # SystemExit runs the application's existing atexit camera/recorder cleanup.
    raise SystemExit(0)


def main():
    import visionedge_server as server
    signal.signal(signal.SIGTERM, terminate)
    install_startup_retry(server.EDGE)
    server.main()


if __name__ == '__main__':
    main()

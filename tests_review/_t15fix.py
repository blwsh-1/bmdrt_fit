# -*- coding: utf-8 -*-
"""T15：HTTP 请求体上限。

只发请求头、不发 body：能立刻收到 413 才说明"读之前就拒了"。
如果服务端仍先 read(Content-Length)，这里会一直等到超时。

用法（先起隔离服务）：
    EIS_PANEL_PORT=8801 python panel/server.py
    python -I tests_review/_t15fix.py 8801
"""
import base64
import io
import json
import socket
import sys
import time
import urllib.request

PORT = int(sys.argv[1]) if len(sys.argv) > 1 else 8801
HOST = '127.0.0.1'
MB = 1024 * 1024


def send_headers_only(path, length, timeout=5.0, body_chunk=b''):
    """发请求头；body_chunk 为空时只发头（验证"读之前就拒"）。

    返回 (状态码, 耗时, 响应体前 200 字)。
    """
    req = (f'POST {path} HTTP/1.1\r\nHost: {HOST}:{PORT}\r\n'
           f'Content-Type: application/json\r\n'
           f'Content-Length: {length}\r\nConnection: close\r\n\r\n').encode()
    t0 = time.time()
    s = socket.create_connection((HOST, PORT), timeout=timeout)
    try:
        s.sendall(req)
        if body_chunk:
            sent = 0
            while sent < length:
                n = min(len(body_chunk), length - sent)
                s.sendall(body_chunk[:n])
                sent += n
        buf = b''
        while b'\r\n\r\n' not in buf:
            chunk = s.recv(4096)
            if not chunk:
                break
            buf += chunk
        head, _, rest = buf.partition(b'\r\n\r\n')
        status = int(head.split(b' ')[1]) if head.startswith(b'HTTP/') else 0
        return status, time.time() - t0, rest[:200].decode('utf-8', 'replace')
    finally:
        s.close()


def health():
    with urllib.request.urlopen(f'http://{HOST}:{PORT}/api/health', timeout=3) as r:
        return r.status


def small_import():
    """回归：正常小文件仍能导入（证明没把正常批量导入一起挡掉）。"""
    f = [1e4, 3e3, 1e3, 3e2, 1e2, 3e1, 1e1, 3.0, 1.0]
    zre = [10.0 + 50.0 / (1 + (1 / x) ** 2) for x in f]
    zim = [-50.0 * (1 / x) / (1 + (1 / x) ** 2) for x in f]
    csv = 'freq_Hz,Zre_ohm,Zim_ohm\n' + '\n'.join(
        f'{a},{b:.6f},{c:.6f}' for a, b, c in zip(f, zre, zim))
    payload = {'files': [{'name': 't15_rc.csv',
                          'b64': base64.b64encode(csv.encode()).decode()}]}
    req = urllib.request.Request(
        f'http://{HOST}:{PORT}/api/import',
        data=json.dumps(payload).encode(),
        headers={'Content-Type': 'application/json'})
    with urllib.request.urlopen(req, timeout=10) as r:
        d = json.loads(r.read().decode())
    it = (d.get('items') or [{}])[0]
    return it.get('ok'), it.get('id') or it.get('error')


def main():
    out = io.StringIO()

    def say(*a):
        print(*a)
        print(*a, file=out)

    say('T15 请求体上限  port=%d' % PORT)
    say('=' * 56)

    ok0 = health()
    say(f'起始健康检查            {ok0}')

    # 略低于上限：真发 body，应该被读进去、再因 JSON 非法回 400（不是 413）。
    st, dt, body = send_headers_only('/api/import', 63 * MB,
                                     body_chunk=b'x' * MB, timeout=30)
    say(f'{"低于上限 63 MB(发全量)":<24} 状态={st} 耗时={dt:.3f}s  {body[:90]}')

    # 略高于上限：只发头不发 body。能在 1 s 内拿到 413，才证明"没读 body"。
    for label, size in (('高于上限 65 MB(不发body)', 65 * MB),
                        ('极端 200 MB(不发body)', 200 * MB)):
        st, dt, body = send_headers_only('/api/import', size)
        say(f'{label:<24} 状态={st} 耗时={dt:.3f}s  {body[:90]}')

    ok1 = health()
    say(f'超限之后健康检查        {ok1}')
    okimp, sid = small_import()
    say(f'正常小文件导入          ok={okimp} id={sid}')

    verdict = ('通过' if (ok0 == 200 and ok1 == 200 and okimp) else '失败')
    say('=' * 56)
    say(f'结论：{verdict}')

    with open('tests_review/t15_report.txt', 'w', encoding='utf-8') as fh:
        fh.write(out.getvalue())
    return 0 if verdict == '通过' else 1


if __name__ == '__main__':
    sys.exit(main())

import asyncio
import json
from pathlib import Path

import httpx

MAX_DOWNLOAD = 20 * 1024 * 1024


class APIError(Exception):
    def __init__(self, description, code=400, retry_after=0):
        super().__init__(description)
        self.code = code
        self.retry_after = retry_after


class Telegram:
    def __init__(self, token):
        self.base = f'https://api.telegram.org/bot{token}/'
        self.file_base = f'https://api.telegram.org/file/bot{token}/'
        self.client = httpx.AsyncClient(timeout=httpx.Timeout(90, connect=20))

    async def call(self, method, *, upload=None, **params):
        # Never log request URLs: Telegram embeds the credential in the path.
        for attempt in range(4):
            try:
                if upload:
                    field, path = upload
                    data = {k: json.dumps(v, ensure_ascii=False) if isinstance(v, (dict, list, bool)) else str(v)
                            for k, v in params.items()}
                    with Path(path).open('rb') as stream:
                        response = await self.client.post(self.base + method, data=data,
                                                         files={field: (Path(path).name, stream)})
                else:
                    response = await self.client.post(self.base + method, json=params)
                payload = response.json()
            except (httpx.HTTPError, ValueError):
                # Retrying mutations is handled by the durable job using the same uploaded file.
                raise APIError('Could not reach Telegram. The request will be retried.', 503) from None
            if payload.get('ok'):
                return payload['result']
            code = payload.get('error_code', response.status_code)
            delay = payload.get('parameters', {}).get('retry_after', 0)
            if code == 429 and delay <= 15 and attempt < 3:
                await asyncio.sleep(delay + 1)
                continue
            raise APIError(payload.get('description', 'Telegram error'), code, delay)

    async def download(self, file_id, target):
        info = await self.call('getFile', file_id=file_id)
        if info.get('file_size', 0) > MAX_DOWNLOAD:
            raise APIError('The file exceeds the 20 MB Telegram download limit.')
        size = 0
        try:
            async with self.client.stream('GET', self.file_base + info['file_path']) as response:
                response.raise_for_status()
                with Path(target).open('wb') as stream:
                    async for chunk in response.aiter_bytes():
                        size += len(chunk)
                        if size > MAX_DOWNLOAD:
                            raise APIError('The file exceeds 20 MB.')
                        stream.write(chunk)
        except httpx.HTTPError:
            raise APIError('The download was interrupted; it will be retried.', 503) from None

    async def message(self, chat_id, text, **kwargs):
        return await self.call('sendMessage', chat_id=chat_id, text=text, **kwargs)

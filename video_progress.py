"""Opt-in, private, bounded response journal; no images or API keys on disk."""
import hashlib
import json
import os
from pathlib import Path
import time
import uuid
import re
import stat
from . import core

MAX_TOTAL = 128 * 1024**2


def fingerprint(value):
    return hashlib.sha256(json.dumps(value,sort_keys=True,ensure_ascii=False,allow_nan=False,separators=(',',':')).encode()).hexdigest()


def source_fingerprint(video,images,audio=None,*,embedded_audio=False):
    from . import video as adapter
    hasher=hashlib.sha256()
    def tensor(value):
        hasher.update(str(tuple(value.shape)).encode());hasher.update(str(value.dtype).encode())
        for item in value:
            core.interrupted()
            flat=item.detach().reshape(-1)
            for offset in range(0,flat.numel(),65536):
                core.interrupted()
                import torch
                hasher.update(flat[offset:offset+65536].cpu().contiguous().view(torch.uint8).numpy().tobytes())
    def audio_bytes(value, marker):
        if not isinstance(value,dict) or type(value.get('sample_rate')) is not int:
            raise core.StrataError('Connect AUDIO with waveform and integer sample_rate')
        waveform=value.get('waveform')
        if (not 8000<=value['sample_rate']<=192000 or not hasattr(waveform,'shape')
                or len(waveform.shape)!=3 or waveform.shape[0]!=1
                or not 1<=waveform.shape[1]<=8 or waveform.shape[-1]<1):
            raise core.StrataError('AUDIO requires one batch, 1–8 channels and 8–192 kHz')
        hasher.update(marker)
        hasher.update(str(value['sample_rate']).encode())
        if hasattr(waveform,'detach'):
            tensor(waveform)
        else:
            import numpy as np
            if not isinstance(waveform,np.ndarray) or waveform.dtype.kind not in 'biuf':
                raise core.StrataError('AUDIO waveform must contain real numeric samples')
            hasher.update(str(tuple(waveform.shape)).encode())
            hasher.update(str(waveform.dtype).encode())
            for channel in waveform[0]:
                for offset in range(0,channel.size,65536):
                    core.interrupted()
                    hasher.update(np.ascontiguousarray(channel[offset:offset+65536]).tobytes())
    def source(item,with_audio=False):
        name=adapter.official_type(item);hasher.update(name.encode())
        if name=='VideoFromList':
            override = with_audio and item.complete_audio is not None
            if override:
                audio_bytes(item.complete_audio,b'composite-audio')
            # File payloads already include their own track; the override
            # takes precedence over any separately supplied child waveform.
            for child in item.videos:source(child,with_audio and not override)
        elif name=='VideoFromComponents':
            components=item.get_components();hasher.update(str(components.frame_rate).encode());tensor(components.images)
            if getattr(components,'alpha',None) is not None:tensor(components.alpha)
            if with_audio and getattr(components,'audio',None) is not None:
                audio_bytes(components.audio,b'component-audio')
        else:
            state,crop,local=adapter.file_source(item)
            hasher.update(fingerprint({k:v for k,v in state.items() if isinstance(v,(str,int,float,bool,type(None)))}).encode())
            hasher.update(str(crop).encode())
            if isinstance(local,(str,Path)):
                with Path(local).open('rb') as stream:
                    for block in iter(lambda:stream.read(4*1024**2),b''):
                        core.interrupted();hasher.update(block)
            else:
                buffer=local.getbuffer()
                try:
                    for offset in range(0,len(buffer),4*1024**2):core.interrupted();hasher.update(buffer[offset:offset+4*1024**2])
                finally:buffer.release()
    if video is not None:source(video,embedded_audio)
    else:tensor(images)
    if audio is not None:audio_bytes(audio,b'provided-audio')
    return hasher.hexdigest()


class Journal:
    def __init__(self,key,config,*,clear=False):
        if not isinstance(key,str) or not re.fullmatch('[0-9a-f]{64}',key):raise core.StrataError('Invalid private video progress identity')
        if type(clear) is not bool:raise core.StrataError('Invalid video progress clear setting')
        self.key=key;self.pending={};self.hits=0;self.bound=False
        self.clear_on_bind=clear
        self.directory=core.HOME/'video-progress'
        for path in [self.directory,*self.directory.parents]:
            if path.is_symlink() or getattr(path,'is_junction',lambda:False)():raise core.StrataError('Linked video progress directory')
        self.directory.mkdir(parents=True,exist_ok=True)
        self.path=self.directory/(key+'.json')
        now=time.time()
        self._reclaim_expired(now, skip_recent=True)
        if not self.path.exists() and len(list(self.directory.glob('*.json')))>=128:
            # Copied/restored journals can look new on disk. Only pay for
            # reading their persisted expiry when storage is under pressure.
            self._reclaim_expired(now)
            if len(list(self.directory.glob('*.json')))>=128:
                raise core.StrataError('Clear older saved video progress before starting another task')
        self.value={'contract_version':1,'config':config,'responses':{},'expires':now+86400}
        if not clear:self._reload(now)

    @staticmethod
    def _remove_expired(path, info):
        def identity(entry):
            return entry.st_dev,entry.st_ino,entry.st_size,entry.st_mtime_ns,entry.st_ctime_ns
        try:
            # Do not delete a new snapshot published while parsing the old one.
            if identity(path.lstat())==identity(info):
                path.unlink(missing_ok=True)
        except OSError:
            pass  # On Windows an open reader can temporarily prevent removal.

    def _reclaim_expired(self, now, *, skip_recent=False):
        for path in self.directory.glob('*.json'):
            if path==self.path or not re.fullmatch('[0-9a-f]{64}',path.stem):continue
            try:
                info=path.lstat()
                if (not stat.S_ISREG(info.st_mode) or info.st_size>8*1024**2
                        or (skip_recent and now-info.st_mtime<=86400)):
                    continue
                stored=core.json_loads(path.read_text(encoding='utf-8'))
                if (not isinstance(stored,dict) or type(stored.get('contract_version')) is not int
                        or stored['contract_version']!=1 or not isinstance(stored.get('config'),dict)
                        or not isinstance(stored.get('responses'),dict)):
                    continue
                expiry=stored.get('expires')
                if type(expiry) in (int,float) and expiry<=now:
                    self._remove_expired(path,info)
            except (OSError,UnicodeError,core.StrataError):
                continue  # An unavailable old journal must not block unrelated work.

    def _reload(self,now=None):
        now=time.time() if now is None else now
        config=self.value['config']
        self.value={'contract_version':1,'config':config,'responses':{},'expires':now+86400}
        try:
            info=self.path.lstat()
            if not stat.S_ISREG(info.st_mode) or info.st_size>8*1024**2:
                raise core.StrataError('Invalid saved video progress')
            saved=core.json_loads(self.path.read_text(encoding='utf-8'))
        except FileNotFoundError:
            return  # A concurrent clear/expiry happened before this snapshot.
        if (not isinstance(saved,dict) or saved.get('contract_version')!=1
                or type(saved.get('expires')) not in (int,float)
                or not isinstance(saved.get('responses'),dict)
                or len(saved['responses'])>768 or any(not re.fullmatch('[0-9a-f]{64}',k) or not isinstance(v,dict) for k,v in saved['responses'].items())):
            raise core.StrataError('Invalid saved video response journal')
        if saved['expires']<=now:
            # A copied file's fresh mtime cannot revive expired evidence.
            self._remove_expired(self.path,info)
        else:
            if saved.get('config')!=config:raise core.StrataError('Saved video source or analysis options changed')
            self.value=saved

    def validate_profile(self,profile):
        # Called with the actual profile under its lease, before service startup.
        expected=self.value['config'].get('profile_context')
        if expected is not None and fingerprint({k:v for k,v in profile.items() if k!='api_key'})!=expected:
            raise core.StrataError('Service profile changed while video analysis was queued; run it again')

    def bind(self,status,client,check):
        # Runtime signature excludes uptime and instance ID, so restarting the
        # same software/model can reuse progress; a software/config change cannot.
        # Construction happens before acquiring the profile/service lease. A
        # queued run must re-read stages (or a clear) committed while it waited.
        clearing=not self.bound and self.clear_on_bind
        if not self.bound and not clearing:
            self._reload()
        cap=client.request('/v1/video/capabilities',check=check,timeout=5)
        signature=cap.get('runtime_context')
        if not isinstance(signature,str) or len(signature)!=64:raise core.StrataError('Saving progress requires a runtime with a video configuration fingerprint')
        context=fingerprint({'runtime':signature,'model':status['model'],'package':status.get('package_version')})
        if 'context' in self.value and self.value['context']!=context:raise core.StrataError('Model or runtime changed; clear saved progress or use a new progress key')
        if clearing:
            # The lease serializes this deletion with older jobs. Verify the
            # replacement service first so a failed handshake cannot erase a
            # recoverable journal.
            check()
            if self.path.is_symlink() or getattr(self.path,'is_junction',lambda:False)():
                raise core.StrataError('Linked video progress path')
            self.path.unlink(missing_ok=True)
            self.clear_on_bind=False
        self.value['context']=context;self.bound=True

    def get(self,request):
        if not self.bound:raise core.StrataError('Video journal has not been bound to the runtime')
        value=self.value['responses'].get(fingerprint(request))
        if value is not None:self.hits+=1
        return value

    def record(self,request,response):
        raw=json.dumps(response,ensure_ascii=False,allow_nan=False)
        if len(raw.encode())>128*1024:raise core.StrataError('Video response exceeds the checkpoint budget')
        self.pending[fingerprint(request)]=response

    def _occupied(self):
        occupied=0
        for path in self.directory.glob('*.json'):
            if path==self.path:continue
            try:
                info=path.lstat()
            except FileNotFoundError:
                continue  # A different workflow may have reclaimed an expired record.
            if stat.S_ISREG(info.st_mode):occupied+=info.st_size
        return occupied

    def commit(self):
        if not self.pending:return
        merged={**self.value['responses'],**self.pending}
        if len(merged)>768:raise core.StrataError('Video checkpoint exceeds the stage limit')
        value={**self.value,'responses':merged,'expires':time.time()+86400}
        raw=json.dumps(value,ensure_ascii=False,allow_nan=False).encode()
        if len(raw)>8*1024**2:raise core.StrataError('Video checkpoint exceeds 8 MiB')
        # Replacing this journal supersedes its previous bytes. If storage is
        # tight, reclaim expired peers even after a copy refreshed their mtime.
        if self._occupied()+len(raw)>MAX_TOTAL:
            self._reclaim_expired(time.time())
            if self._occupied()+len(raw)>MAX_TOTAL:
                raise core.StrataError('Local video checkpoint storage is full')
        temp=self.path.with_suffix('.'+uuid.uuid4().hex+'.tmp')
        try:
            with temp.open('xb') as stream:stream.write(raw);stream.flush();os.fsync(stream.fileno())
            os.replace(temp,self.path)
        finally:temp.unlink(missing_ok=True)
        self.value=value;self.pending.clear()

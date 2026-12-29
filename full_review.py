"""Explicit automatic-mode survey; only user consent can authorize its winner."""
from network_policy import connect_candidate
import time
from dataclasses import asdict
from bandwidth import DownloadBudget
from policy import ScopeStop
from route_policy import pause_reason
from radio import eligible, shortlist


def evaluate_all(worker, scope):
    from scout import ScoutStop, wait_connected
    stop = ScoutStop(worker, ScopeStop(worker.stop, worker.control, scope.generation))
    review = worker.survey_review
    native, emit, config = worker.native, worker.emit, review.config
    pair = stop.live_pair()
    if not pair: return
    primary, scout = pair
    reason = pause_reason(native, primary, scout, config=config)
    if reason:
        emit('scoutstatus', reason)
        return
    identity = (primary.state, primary.ssid, primary.ipv4)
    if not stop.live_pair(): return
    native.radio_on(scout.guid)
    if stop.is_set(): return
    native.scan(scout.guid)
    if stop.wait(config['scan_wait_seconds']): return
    rows = native.visible_networks(scout.guid)
    emit('scout_inventory', (scout.guid, [dict(r, adapter_name=scout.name, adapter_guid=scout.guid) for r in rows]))
    if scope.preselect:
        enriched = worker.control.radio.read(native, scout.guid, rows)
        candidates = shortlist(enriched, config, primary.ssid)
        emit('log', f'智能预筛选 · {scout.name} 按信号、波动和同信道数量优先实测 {len(candidates)} 个网络。')
    else:
        candidates = sorted({r['ssid'] for r in rows if eligible(r, config, primary.ssid)})
    emit('comparison_begin', candidates)
    emit('log', f'一键评测：{len(candidates)} 个候选，每网观察 {config["manual_observe_seconds"]:g} 秒，连接和测速另计。')
    budget = DownloadBudget()
    results = []

    def assess(ssid, baseline=False):
        nonlocal budget
        if stop.is_set(): return None
        if config['manual_download_enabled'] and budget.remaining < 2*1024*1024:
            emit('scoutstatus', '一键评测：本批测速额度已用完，稍候继续下一批')
            if stop.wait(config['manual_compare_interval_seconds']): return None
            budget = DownloadBudget()
        pair = stop.live_pair()
        if not pair: return None
        if baseline:
            adapter = pair[0]
        else:
            connect_candidate(native, scout.guid, ssid, config)
            adapter = wait_connected(native, scout.guid, ssid, config['connect_timeout_seconds'], stop)
        if stop.is_set(): return None
        if not adapter: raise RuntimeError('连接或获取地址超时')
        result = review.assess(native, adapter, worker.quality, stop, budget, emit)
        if result is not None and not stop.is_set():
            emit('quality', result.row())
            emit('log', f'一键评测 {ssid} · {result.note}')
        return result

    for index, ssid in enumerate(candidates, 1):
        if stop.is_set(): return
        emit('comparison_progress', dict(current=index, total=len(candidates), ssid=ssid))
        try:
            result = assess(ssid)
            if result is not None: results.append(result)
        except Exception as exc:
            emit('log', f'一键评测 {ssid} 未完成：{exc}')
            emit('comparison_deferred', dict(ssid=ssid, reason='本次评测失败：'+str(exc)))
    if stop.is_set(): return
    rank = lambda r: r.score + min(20, r.download_mbps or 0)
    qualified = sorted((r for r in results if review.eligible(r)), key=rank, reverse=True)
    # Refresh old finalists before comparing with the current connection.
    best = None
    refreshed = set()
    while qualified:
        if stop.is_set(): return
        qualified.sort(key=rank, reverse=True)
        result = qualified.pop(0)
        if not 0 <= time.time()-result.measured_at <= config['candidate_max_age_seconds']/2:
            if result.ssid in refreshed: continue
            refreshed.add(result.ssid)
            emit('scoutstatus', f'一键评测：复核较早测得的候选 {result.ssid}')
            try: result = assess(result.ssid)
            except Exception: continue
            if result is not None and review.eligible(result): qualified.append(result)
            continue
        best = result
        break
    current = None
    pair = stop.live_pair()
    if not pair: return
    fresh = pair[0]
    if (fresh.state, fresh.ssid, fresh.ipv4) != identity:
        emit('scoutstatus', '一键评测期间主连接已变化，本次不推荐，请重新评测')
        return
    if best and primary.state == 1 and primary.ipv4:
        emit('scoutstatus', '一键评测：原地评估当前主连接作为对照')
        try: current = assess(primary.ssid, baseline=True)
        except Exception:
            emit('scoutstatus', '当前主连接基线评估失败，本次不推荐')
            return
    if stop.is_set(): return
    emit('comparison_complete', [r.row() for r in results])
    pair = stop.live_pair()
    if not pair: return
    fresh = pair[0]
    if (fresh.state, fresh.ssid, fresh.ipv4) != identity:
        emit('scoutstatus', '主连接已变化，本次推荐取消')
    elif best is None:
        emit('scoutstatus', '一键评测完成：没有符合稳定性及速度要求的候选，保持当前连接')
    elif current and current.online and (not review.eligible(current) or rank(current) >= rank(best)):
        emit('scoutstatus', '一键评测完成：当前网络已是最佳，或当前对照数据不足，保持连接')
    elif not 0 <= time.time()-best.measured_at <= config['candidate_max_age_seconds']:
        emit('scoutstatus', '最佳候选结果已过期，请重新评测')
    else:
        proposal = worker.control.propose_review(best.ssid, primary.ssid, scope.generation,
                                                best.row(), config['proposal_lifetime_seconds'])
        if proposal:
            emit('proposal', asdict(proposal))
            emit('scoutstatus', f'一键评测完成：推荐 {best.ssid}，等待确认；不确认不切换')

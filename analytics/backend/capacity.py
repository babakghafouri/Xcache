"""Read filesystem capacity without reading cache files or exposing host paths."""
import os

def cache_capacity(path='/host/cache-capacity', configured=False):
    result={'available':False,'scope':'cache_filesystem'}
    if not configured:
        return {**result,'error':'Cache capacity path not configured'}
    try:
        v=os.statvfs(path)
        device=os.stat(path).st_dev
        unit=v.f_frsize or v.f_bsize
        total=v.f_blocks*unit
        free=v.f_bfree*unit
        available=v.f_bavail*unit
        if not 0<=available<=free<=total or total<=0:
            raise ValueError('Invalid filesystem counters')
    except (OSError,ValueError):
        return {**result,'error':'Cache filesystem capacity unavailable'}
    used=total-free
    return {'available':True,'scope':'cache_filesystem','total_bytes':total,
            'used_bytes':used,'free_bytes':available,'reserved_bytes':free-available,
            'used_pct':100*used/total,'device':f'{os.major(device)}:{os.minor(device)}'}

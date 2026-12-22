"""Explicit additional storage roots; registering a root never authorizes deletion."""
import json
from pathlib import Path
from .storage_inventory_service import StorageRoot

def registered_roots(workspace):
    path=Path(workspace)/'storage-roots.json'
    if not path.exists():return []
    data=json.loads(path.read_text(encoding='utf-8'))
    if not isinstance(data,dict) or not isinstance(data.get('roots'),list):raise ValueError('额外存储目录清单无效')
    result=[]
    for item in data['roots']:
        root=Path(item['path'])
        if not root.is_absolute() or root==Path(root.anchor):raise ValueError('不能注册整盘为软件目录')
        kind=item.get('kind','archives')
        if kind not in {'archives','knowledge','results','program'}:raise ValueError('存储类别无效')
        result.append(StorageRoot(kind,root))
    return result

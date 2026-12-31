import math
def finite(v):return isinstance(v,(int,float)) and not isinstance(v,bool) and math.isfinite(v) and v>=0

def plain(value):
    if isinstance(value,dict):
        if value.get('kind') in ('dict','table','attribute_map') and 'entries' in value or 'entries' in value and 'array' in value:
            result={}
            for entry in value['entries']:
                key=str(entry['key'])
                if key in result:raise ValueError('duplicate snapshot key')
                result[key]=plain(entry['value'])
            for entry in value.get('array',[]):
                key=str(entry['index'])
                if key in result:raise ValueError('duplicate snapshot key')
                result[key]=plain(entry['value'])
            return result
        if value.get('kind')=='list':return [plain(x) for x in value['items']]
        return {k:plain(v) for k,v in value.items()}
    if isinstance(value,list):return [plain(v) for v in value]
    return value

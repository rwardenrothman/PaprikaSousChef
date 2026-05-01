import pandas as pd
import hashlib, hmac
from uuid import uuid4
from tqdm import tqdm

from feb2026 import data

DB_URI = r'sqlite:///C:/Users/rward/AppData/Local/Paprika Recipe Manager 3/Database/Paprika.sqlite'

if __name__ == '__main__':
    settings = pd.read_sql_table('settings', DB_URI, index_col='name')
    token = settings.at['SyncToken', 'value'].strip('"').encode()

    new_data = []
    for cur_data in tqdm(data):
        cur_uid = str(uuid4())
        new_data.append(dict(
            uid=cur_uid,
            name=cur_data['meal'],
            date=cur_data['date'],
            sync_hash=hmac.new(token, cur_uid.encode(), hashlib.blake2s).hexdigest()
        ))

    new_meals = pd.DataFrame(new_data)
    new_meals['status'] = 'modified'
    new_meals['order_flag'] = 0
    new_meals['original_type'] = 0
    new_meals['is_synced'] = 0
    new_meals['type_uid'] = '47EB21FA-9F08-4CBE-B29B-D48C4805EE77'

    new_meals.to_sql('meals', DB_URI, if_exists='append', index=False)

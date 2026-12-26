"""Lossless representations shared by planner receipts, admission and prompts."""
from peritus.research.files import canonical


def columnar_rows(rows):
    """Losslessly remove repeated field names from uniform planning rows."""
    if not isinstance(rows,list) or not rows or not all(isinstance(row,dict) for row in rows):return rows
    columns=list(rows[0])
    if any(set(row)!=set(columns) for row in rows):return rows
    table={'columns':columns,'rows':[[row[key] for key in columns] for row in rows]}
    return table if len(canonical(table))<len(canonical(rows)) else rows


def expanded_rows(value):
    """Restore our lossless manifest tables before list-based prompt helpers."""
    if isinstance(value,dict) and set(value)=={'columns','rows'}:
        return [dict(zip(value['columns'],row,strict=True)) for row in value['rows']]
    if isinstance(value,dict) and set(value)=={'columns','values','count'}:
        rows=[{} for _ in range(value['count'])]
        for key,column in zip(value['columns'],value['values'],strict=True):
            indices=range(len(rows))
            if isinstance(column,dict) and set(column)=={'present_rows_zero_based','values'}:
                indices=column['present_rows_zero_based']
                if indices!=sorted(set(indices)) or any(type(i) is not int or not 0<=i<len(rows) for i in indices):
                    raise ValueError('Invalid sparse table row positions')
                column=column['values']
            items=([column['repeat']]*len(indices) if isinstance(column,dict) and set(column)=={'repeat'}
                else expanded_rows(column))
            for i,item in zip(indices,items,strict=True):rows[i][key]=item
        return rows
    return value


def nested_columns(rows,*,sparse=False):
    """Lossless column tables also share repeated nested keys and constants."""
    rows=expanded_rows(rows)
    if not isinstance(rows,list) or not rows or not all(isinstance(row,dict) for row in rows):return rows
    keys=list(rows[0])
    if any(set(row)!=set(keys) for row in rows):
        if not sparse:return rows
        keys=list(dict.fromkeys(key for row in rows for key in row))
    if not keys:return rows
    values=[]
    for key in keys:
        indices=[i for i,row in enumerate(rows) if key in row]
        column=[rows[i][key] for i in indices]
        # Equality in Python would collapse distinct JSON values such as 1, true and 1.0.
        first=canonical(column[0])
        packed={'repeat':column[0]} if all(canonical(item)==first for item in column[1:]) else nested_columns(column,sparse=sparse)
        # A missing field and an explicitly unknown (null) metric are
        # different evidence. Sparse columns retain exact present indices.
        values.append(packed if len(indices)==len(rows) else {'present_rows_zero_based':indices,'values':packed})
    table={'columns':keys,'values':values,'count':len(rows)}
    return table if len(canonical(table))<len(canonical(rows)) else rows

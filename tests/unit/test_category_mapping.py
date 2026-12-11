import unittest
import pandas as pd
from shared_analysis.product.category_mapping import CATEGORIES, categorize

class CategoryMappingPatchTests(unittest.TestCase):
    def test_five_categories_and_unknown(self):
        products = pd.DataFrame([
            {'article_id':'1', 'product_type_name':'T-shirt','garment_group_name':'Jersey Basic', 'prod_name':'Long-sleeved T-shirt','detail_desc':'', 'index_group_name':'Ladieswear'},
            {'article_id':'2', 'product_type_name':'Sweater','garment_group_name':'Knitwear','prod_name':'Knit','detail_desc':'', 'index_group_name':'Ladieswear'},
            {'article_id':'3', 'product_type_name':'T-shirt','garment_group_name':'Jersey Basic','prod_name':'Short-sleeved T-shirt','detail_desc':'','index_group_name':'Divided'},
            {'article_id':'4', 'product_type_name':'Blouse','garment_group_name':'Blouses','prod_name':'Blouse','detail_desc':'','index_group_name':'Ladieswear'},
            {'article_id':'5', 'product_type_name':'Jacket','garment_group_name':'Outdoor','prod_name':'Padded jacket','detail_desc':'','index_group_name':'Divided'},
            {'article_id':'6', 'product_type_name':'T-shirt','garment_group_name':'Jersey Basic','prod_name':'T-shirt','detail_desc':'','index_group_name':'Ladieswear'},
            {'article_id':'7', 'product_type_name':'Jacket','garment_group_name':'Outdoor','prod_name':'Jacket','detail_desc':'','index_group_name':'Menswear'},
        ])
        got=categorize(products)
        self.assertEqual(got['musinsa_category'].iloc[:5].tolist(), list(CATEGORIES))
        self.assertTrue(pd.isna(got['musinsa_category'].iloc[5]))
        self.assertTrue(pd.isna(got['musinsa_category'].iloc[6]))
        self.assertEqual(len(got), 7)

    def test_reject_missing_columns(self):
        with self.assertRaises(ValueError):
            categorize(pd.DataFrame({'article_id':['1']}))

if __name__ == '__main__':
    unittest.main()

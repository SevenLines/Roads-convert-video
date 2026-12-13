import datetime
import io
import os

from docxtpl import DocxTemplate

from db import RoadsDB
from models import High, Road, Way
from table_generators.base import TableGeneratorBase
from table_generators.generators import (
    BarriersAggregateGenerator,
    CoverTypeTableAggregateGenerator,
    CrossAggregateGenerator,
    LightAggregateGenerator,
    SignAggregateGenerator,
    TubesAggregateGenerator,
)

TEMPLATES_DIR = os.path.join(
    os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "templates"
)
INVALID_FILENAME_CHARS = '\\/:*?"<>|'


class BaseGenerator:
    template = ""
    tables_generators = {}

    def test_generator(self, road_id, table_generator: type[TableGeneratorBase]):
        db = RoadsDB()
        with db.session() as s:
            road = s.query(Road).filter(Road.id == road_id).first()
            high = s.query(High).join(Way, Way.id == High.way_id) \
                .filter(Way.road_id == road.id).first()
        return table_generator(high.id, road, db)._get_raw_data()

    def generate(self, road_id, save_folder="output", with_image=False):
        doc_template = DocxTemplate(os.path.join(TEMPLATES_DIR, self.template))
        doc = doc_template.get_docx()

        tables_to_fill = []

        db = RoadsDB()
        with db.session() as s:
            road = s.query(Road).filter(Road.id == road_id).first()
            road_length = road.get_length(s)[1]
            high = s.query(High).join(Way, Way.id == High.way_id) \
                .filter(Way.road_id == road.id).first()
            axe = road.get_main_axe_coordinates(s) if with_image else []

        for table in doc.tables:
            key = table.rows[0].cells[0].text[1:-1].strip()
            generator_class = self.tables_generators.get(key)
            if generator_class:
                tables_to_fill.append({
                    'table': table,
                    'generator': generator_class,
                })

        for table_info in tables_to_fill:
            table_info['generator'](high.id, road, db).fill(table_info['table'], doc)

        covers = CoverTypeTableAggregateGenerator(high.id, road, db)._get_raw_data()
        covers['rest'] = road_length - covers['total']

        context = {
            'road_title': road.Name,
            'road_length': road_length,
            'year': datetime.datetime.now().year,
            'covers': covers,
            'signs': SignAggregateGenerator(high.id, road, db)._get_raw_data(),
            'light': LightAggregateGenerator(high.id, road, db)._get_raw_data()['length'],
            'barriers': BarriersAggregateGenerator(high.id, road, db)._get_raw_data()['length'],
            'tubes': TubesAggregateGenerator(high.id, road, db)._get_raw_data(),
            'cross': CrossAggregateGenerator(high.id, road, db)._get_raw_data(),
        }

        if with_image and axe:
            from statistics import mean

            import folium
            from PIL import Image
            from docx.shared import Mm
            from docxtpl import InlineImage
            from selenium import webdriver
            from selenium.webdriver.chrome.options import Options

            points = [(i['lat'], i['lng']) for i in axe]
            map = folium.Map(location=(mean(i['lat'] for i in axe), mean(i['lng'] for i in axe)))
            map.fit_bounds(points)

            options = Options()
            options.add_argument('--headless=new')
            img_data = map._to_png(driver=webdriver.Chrome(options), delay=2)
            img = Image.open(io.BytesIO(img_data))
            img.save('scheme.png')
            context['scheme'] = InlineImage(doc_template, "scheme.png", width=Mm(173))

        doc_template.render(context)

        os.makedirs(save_folder, exist_ok=True)
        name = "".join("-" if ch in INVALID_FILENAME_CHARS else ch for ch in str(road.Name))
        doc_template.save(os.path.join(save_folder, f"{name}.docx"))

# Проверка каталога ВсОШ и ММО

За основу взят каталог bd76f33. Проверка охватывает карточки, блокировавшие выдачу комплектов, и часть связанных задач. Полный каталог из 1362 записей ВсОШ и 1539 записей ММО математическую рецензию не проходил. Идентификаторы, нумерация, годы, состав и порядок исходных записей сохранены. Для каждой правки оставлена исходная ссылка в поле `source`. Ссылки ниже указывают на листок с заданием либо запись базы задач. Это ссылки на источники условий. Составленные решения подписаны как редакционные в тексте и в `check_note`.

## Результат

| Олимпиада и класс | Комплектов до | После | Прибавка |
| --- | ---: | ---: | ---: |
| ВсОШ, 9 | 52 | 59 | 7 |
| ВсОШ, 10 | 53 | 58 | 5 |
| ВсОШ, 11 | 52 | 59 | 7 |
| ММО, 9 | 26 | 29 | 3 |
| ММО, 10 | 37 | 38 | 1 |
| ММО, 11 | 26 | 28 | 2 |

Подсчёт ведётся для каждого класса отдельно через `services.real_probnik.variant_codes`. Тесты сверяют номера задач и размер каждого из 25 возвращённых комплектов. Они проверяют математические записи в ключевых условиях, пути к 23 изображениям, укладку треугольников и два построения ММО. Для запуска из корня проекта без импорта приложения и подключения базы используется `python -B -m pytest --noconftest -p no:cacheprovider -q tests/test_catalog_review_vsosh_mmo.py`.

Обновлены 68 записей ВсОШ и 17 записей ММО. Одиночные записи за 1958, 1959 и 1963 годы не образуют полных комплектов.

## Что проверено

- В задачах ВсОШ о поездке, квадратном трёхчлене, вложенных радикалах и сумме квадратов восстановлены индексы, знаки и границы дробей. В задаче о секущих парабол восстановлены обозначения обеих прямых и множитель длины наклонного отрезка.
- В обоих классах финала 2016 года дана оценка суммы квадратов тройных произведений, а для 11 класса дополнительно обоснован переход к кубам.
- В задачах о раскраске целых чисел и о корнях многочлена 2017 года ранее перепутаны части разборов. Теперь у каждой отдельное доказательство. В раскраске используются только тройки из различных чисел.
- Фрагменты решения убраны из условий f599038e и 1b057005. У 2af48b0c чертёж с центром вспомогательной окружности перенесён к решению. В задаче 9b4f5efa сняты ошибочные ссылки на два чертежа, разрез полностью описан в тексте. Исходные графические файлы сохранены.
- В ММО-2010 № 5 все 36 пар девяти прямых встречаются в маршруте ровно по разу. Отсутствие пересечений внутри звеньев проверяется точными дробями, включая начальную и конечную точки. В ММО-2019 № 6 подсчитаны все пороги разности размеров кучек, а достижимость подтверждена моделированием.
- У 21ed1876 рисунок содержал готовый ответ. Условие и график восстановлены по полному кадру V6 без решения. В f2caac8e из того же источника возвращена отсутствовавшая схема отражения лучей. В 2bc7b5d5 и c024ce13 чертежи перешли к разбору. У 0de5a324, 78e11bb5 и cd38e81d убраны изображения других задач. Разбор c024ce13 задаёт явную укладку, в тесте подсчитываются все 20 200 сторон сетки и 2450 пустых клеток.
- У ed1a2634 доказано произведение по цифрам записи числа и найдены четыре младшие цифры по основанию 2011. Снята ссылка на постороннюю таблицу квадратов.
- В обеих записях ММО за 1963 год исходное неравенство о половине площади сверено с [базой МЦНМО](https://problems.ru/view_problem_details_new.php?id=78505). Ранее в условии стояла промежуточная формула из доказательства. Обе возрастные группы и номер 4 указаны в источнике.
- В 5bd344db и 45742603 граница числа вершин и формула ответа сверены по [листку регионального этапа](https://vos.olimpiada.ru/upload/files/Arhive_tasks/2018-19/region/math/ans-math-10-day2-reg-18-9.pdf#page=5).
- Кадры V6 сверялись визуально по номеру, полному тексту, знакам и формулам. При несовпадении номера или содержания привязка не создавалась. Кадры решений вместо условий не используются. Названия файлов ниже соответствуют источнику в ветке `catalog/olympiad-audit-v6`.

## ВсОШ

| Начало UID | Источник условия | Класс | № | Файл V6 |
| --- | --- | ---: | ---: | --- |
| 8a9739b0 | [2023 · Школьный](https://vos.olimpiada.ru/upload/files/Arhive_tasks/2023-24/school/math/ans-math-9-sch-msk-23-24.pdf) | 9 | 1 | — |
| c469282c | [2023 · Школьный](https://mathus.ru/olymp/VserosMath2024S9.pdf) | 9 | 3 | — |
| 1e4dbec2 | [2023 · Школьный]() | 9 | 6 | — |
| e6f6120c | [2023 · Школьный](https://vos.olimpiada.ru/upload/files/Arhive_tasks/2023-24/school/math/ans-math-9-sch-msk-23-24.pdf) | 9 | 7 | — |
| 01ea6b11 | [2020 · Муниципальный](https://vos.olimpiada.ru/upload/files/Arhive_tasks/2019-20/mun/math/ans-math-9-mun-msk-19-20.pdf) | 9 | 1 | — |
| 9b4f5efa | [2020 · Муниципальный](https://vos.olimpiada.ru/upload/files/Arhive_tasks/2019-20/mun/math/ans-math-9-mun-msk-19-20.pdf) | 9 | 2 | — |
| ad0fdc7f | [2020 · Муниципальный](https://vos.olimpiada.ru/upload/files/Arhive_tasks/2019-20/mun/math/ans-math-9-mun-msk-19-20.pdf) | 9 | 3 | — |
| 01fc6ddb | [2020 · Муниципальный](https://vos.olimpiada.ru/upload/files/Arhive_tasks/2019-20/mun/math/ans-math-9-mun-msk-19-20.pdf) | 9 | 4 | — |
| 202049eb | [2020 · Муниципальный](https://mathus.ru/olymp/VserosMath2020M9.pdf) | 9 | 6 | 045bd233ae68870f75cbe004.png |
| ec371671 | [2019 · Заключительный](https://vos.olimpiada.ru/upload/files/Arhive_tasks/2018-19/final/math/72-ans-math-9-final-18-9.pdf) | 9 | 2 | — |
| 33a5f2c8 | [2019 · Заключительный](https://vos.olimpiada.ru/upload/files/Arhive_tasks/2018-19/final/math/72-ans-math-9-final-18-9.pdf) | 9 | 3 | — |
| 24d9b66e | [2019 · Региональный](https://vos.olimpiada.ru/upload/files/Arhive_tasks/2018-19/region/math/ans-math-9-day1-reg-18-9.pdf) | 9 | 4 | — |
| 80e556d8 | [2019 · Региональный](https://vos.olimpiada.ru/upload/files/Arhive_tasks/2018-19/region/math/ans-math-9-day1-reg-18-9.pdf) | 9 | 5 | 3ab201e3228c97a9e3d03161.png |
| b530014d | [2019 · Региональный](https://vos.olimpiada.ru/upload/files/Arhive_tasks/2018-19/region/math/ans-math-9-day2-reg-18-9.pdf) | 9 | 6 | — |
| 85914004 | [2019 · Региональный](https://vos.olimpiada.ru/upload/files/Arhive_tasks/2018-19/region/math/ans-math-9-day2-reg-18-9.pdf) | 9 | 7 | 08127eb194992a6fd4a02a0b.png |
| 2904f99b | [2019 · Заключительный](https://vos.olimpiada.ru/upload/files/Arhive_tasks/2018-19/final/math/72-ans-math-9-final-18-9.pdf) | 9 | 7 | 2736797a622825722d765dc8.png |
| 5012eb0f | [2019 · Заключительный](https://vos.olimpiada.ru/upload/files/Arhive_tasks/2018-19/final/math/72-ans-math-9-final-18-9.pdf) | 9 | 8 | — |
| d291502c | [2019 · Региональный](https://vos.olimpiada.ru/upload/files/Arhive_tasks/2018-19/region/math/ans-math-9-day2-reg-18-9.pdf) | 9 | 8 | — |
| 5bd344db | [2019 · Региональный](https://vos.olimpiada.ru/upload/files/Arhive_tasks/2018-19/region/math/ans-math-9-day2-reg-18-9.pdf) | 9 | 9 | — |
| 147331d3 | [2019 · Региональный](https://mathus.ru/olymp/VserosMath2019R9.pdf) | 9 | 10 | — |
| 295d2396 | [2018 · Муниципальный](https://vos.olimpiada.ru/upload/files/Arhive_tasks/2017-18/mun/math/ans-math-9-mun-msk-17-8.pdf) | 9 | 1 | — |
| 21ed1876 | [2018 · Муниципальный](https://vos.olimpiada.ru/upload/files/Arhive_tasks/2017-18/mun/math/ans-math-9-mun-msk-17-8.pdf) | 9 | 2 | 1817c0dba6adf07c4c8b83a7.png |
| f599038e | [2018 · Муниципальный](https://vos.olimpiada.ru/upload/files/Arhive_tasks/2017-18/mun/math/ans-math-9-mun-msk-17-8.pdf) | 9 | 3 | — |
| e4ad37ca | [2018 · Муниципальный](https://vos.olimpiada.ru/upload/files/Arhive_tasks/2017-18/mun/math/ans-math-9-mun-msk-17-8.pdf) | 9 | 5 | 3ddf84534bbccce8d81c67a4.png |
| a2930683 | [2016 · Заключительный](https://vos.olimpiada.ru/upload/files/Arhive_tasks/2015-16/final/math/ans-math-9-day1-final-15-6.pdf) | 9 | 1 | 1b734efd98e3d32b60462dd8.png |
| 4d38650d | [2016 · Заключительный](https://vos.olimpiada.ru/upload/files/Arhive_tasks/2015-16/final/math/ans-math-9-day1-final-15-6.pdf) | 9 | 4 | 341bb6807c9f59ed73ff0f39.png |
| cdfeb49c | [2016 · Заключительный](https://vos.olimpiada.ru/upload/files/Arhive_tasks/2015-16/final/math/ans-math-9-day2-final-15-6.pdf) | 9 | 5 | — |
| 5d28cbcc | [2016 · Заключительный](https://vos.olimpiada.ru/upload/files/Arhive_tasks/2015-16/final/math/ans-math-9-day2-final-15-6.pdf) | 9 | 8 | — |
| c504d5bd | [2010 · Региональный](https://vos.olimpiada.ru/upload/files/Arhive_tasks/2009-2010/region_tasks/new-cut/math/ans-math-9-day1-reg-2009-10.pdf) | 9 | 4 | — |
| b76f226a | [2010 · Региональный](https://vos.olimpiada.ru/upload/files/Arhive_tasks/2009-2010/region_tasks/new-cut/math/ans-math-9-day2-reg-2009-10.pdf) | 9 | 6 | — |
| a2e9ac57 | [2024 · Школьный](https://vos.cpm.moscow/upload/files/Arhive_tasks/2024-25/school/math/tasks-math-10-sch-msk-24-25.pdf) | 10 | 2 | — |
| 0cb7ad7b | [2024 · Школьный](https://vos.cpm.moscow/upload/files/Arhive_tasks/2024-25/school/math/tasks-math-10-sch-msk-24-25.pdf) | 10 | 6 | — |
| 9aef585b | [2024 · Школьный](https://vos.cpm.moscow/upload/files/Arhive_tasks/2024-25/school/math/tasks-math-10-sch-msk-24-25.pdf) | 10 | 8 | — |
| 45742603 | [2019 · Региональный](https://vos.olimpiada.ru/upload/files/Arhive_tasks/2018-19/region/math/ans-math-10-day2-reg-18-9.pdf) | 10 | 9 | — |
| 1b057005 | [2018 · Региональный](https://vos.olimpiada.ru/upload/files/Arhive_tasks/2017-18/region/math/ans-math-10-day1-reg-17-8.pdf) | 10 | 1 | — |
| a13dc114 | [2018 · Заключительный](https://vos.olimpiada.ru/upload/files/Arhive_tasks/2017-18/final/math/72-ans-math-10-final-17-8.pdf) | 10 | 2 | — |
| 98d2c044 | [2018 · Региональный](https://vos.olimpiada.ru/upload/files/Arhive_tasks/2017-18/region/math/ans-math-10-day1-reg-17-8.pdf) | 10 | 3 | — |
| 2af48b0c | [2018 · Региональный](https://vos.olimpiada.ru/upload/files/Arhive_tasks/2017-18/region/math/ans-math-10-day1-reg-17-8.pdf) | 10 | 4 | — |
| 4da71f92 | [2018 · Региональный](https://vos.olimpiada.ru/upload/files/Arhive_tasks/2017-18/region/math/ans-math-10-day2-reg-17-8.pdf) | 10 | 9 | — |
| 25d0afd1 | [2017 · Заключительный](https://vos.olimpiada.ru/upload/files/Arhive_tasks/2016-17/final/math/ans-math-10-tur1-final-16-7.pdf) | 10 | 1 | 0ab210b96c783d7a54e589b2.png |
| 307f890a | [2017 · Муниципальный](https://vos.olimpiada.ru/upload/files/Arhive_tasks/2016-17/mun/math/ans-math-10-msk-mun-16-7.pdf) | 10 | 1 | 22b38928e526faffd8c08af4.png |
| 9a9045d7 | [2017 · Муниципальный](https://vos.olimpiada.ru/upload/files/Arhive_tasks/2016-17/mun/math/ans-math-10-msk-mun-16-7.pdf) | 10 | 2 | 33489ec6c5abae45ca357bcf.png |
| 609d508b | [2013 · Заключительный](https://olympiads.mccme.ru/vmo/2014/final/sheets1.PDF#page=2) | 10 | 2 | — |
| cd38e81d | [2010 · Региональный](https://vos.olimpiada.ru/upload/files/Arhive_tasks/2009-2010/region_tasks/new-cut/math/ans-math-10-day1-reg-2009-10.pdf) | 10 | 1 | — |
| a4c514f3 | [2010 · Региональный](https://vos.olimpiada.ru/upload/files/Arhive_tasks/2009-2010/region_tasks/new-cut/math/ans-math-10-day2-reg-2009-10.pdf) | 10 | 5 | — |
| 6c40a776 | [2010 · Региональный](https://vos.olimpiada.ru/upload/files/Arhive_tasks/2009-2010/region_tasks/new-cut/math/ans-math-10-day2-reg-2009-10.pdf) | 10 | 6 | — |
| 73bb47b8 | [2020 · Школьный](https://vos.olimpiada.ru/upload/files/Arhive_tasks/2020-21/school/math/ans-math-4-11-sch-msk-20-21.pdf) | 11 | 1 | — |
| 1f678748 | [2020 · Школьный](https://vos.olimpiada.ru/upload/files/Arhive_tasks/2020-21/school/math/ans-math-4-11-sch-msk-20-21.pdf) | 11 | 7 | — |
| 59250b61 | [2019 · Муниципальный](https://vos.olimpiada.ru/upload/files/Arhive_tasks/2018-19/mun/math/ans-math-11-mun-18-9.pdf) | 11 | 2 | — |
| a48f768d | [2019 · Муниципальный](https://vos.olimpiada.ru/upload/files/Arhive_tasks/2018-19/mun/math/ans-math-11-mun-18-9.pdf) | 11 | 3 | — |
| f01a5c39 | [2019 · Региональный](https://mathus.ru/olymp/VserosMath2019R11.pdf) | 11 | 6 | — |
| 016ffa13 | [2019 · Региональный](https://mathus.ru/olymp/VserosMath2019R11.pdf) | 11 | 7 | — |
| 16822a56 | [2019 · Региональный](https://mathus.ru/olymp/VserosMath2019R11.pdf) | 11 | 9 | 27ed6422a23447447ffab5d0.png |
| eae81f38 | [2019 · Региональный](https://vos.olimpiada.ru/upload/files/Arhive_tasks/2018-19/region/math/tasks-math-11-day2-reg-18-9.pdf#page=1) | 11 | 10 | — |
| 90a155e8 | [2018 · Муниципальный](https://vos.olimpiada.ru/upload/files/Arhive_tasks/2017-18/mun/math/ans-math-11-mun-msk-17-8.pdf) | 11 | 1 | — |
| c08490dc | [2018 · Муниципальный](https://vos.olimpiada.ru/upload/files/Arhive_tasks/2017-18/mun/math/ans-math-11-mun-msk-17-8.pdf) | 11 | 3 | 26f4f5e848841d8b2f4ee5db.png |
| 2b02ef44 | [2018 · Муниципальный](https://vos.olimpiada.ru/upload/files/Arhive_tasks/2017-18/mun/math/ans-math-11-mun-msk-17-8.pdf) | 11 | 5 | 04a71c659221f995ab1c7f1d.png |
| af165ee4 | [2017 · Муниципальный](https://vos.olimpiada.ru/upload/files/Arhive_tasks/2016-17/mun/math/ans-math-11-msk-mun-16-7.pdf) | 11 | 1 | — |
| 97e791d0 | [2017 · Муниципальный](https://vos.olimpiada.ru/upload/files/Arhive_tasks/2016-17/mun/math/ans-math-11-msk-mun-16-7.pdf) | 11 | 3 | — |
| dc5e5f94 | [2017 · Муниципальный](https://vos.olimpiada.ru/upload/files/Arhive_tasks/2016-17/mun/math/ans-math-11-msk-mun-16-7.pdf) | 11 | 4 | — |
| 1883e4d9 | [2017 · Муниципальный](https://vos.olimpiada.ru/upload/files/Arhive_tasks/2016-17/mun/math/ans-math-11-msk-mun-16-7.pdf) | 11 | 6 | — |
| 2bc7b5d5 | [2016 · Заключительный](https://vos.olimpiada.ru/upload/files/Arhive_tasks/2015-16/final/math/ans-math-11-day1-final-15-6.pdf) | 11 | 2 | — |
| c024ce13 | [2016 · Заключительный](https://olimpiada.ru/activity/74/tasks) | 11 | 3 | — |
| 43b89e5e | [2016 · Заключительный](https://vos.olimpiada.ru/upload/files/Arhive_tasks/2015-16/final/math/ans-math-11-day2-final-15-6.pdf) | 11 | 7 | — |
| 0de5a324 | [2013 · Муниципальный](https://vos.olimpiada.ru/upload/files/Arhive_tasks/2013-14/okrug_tasks/math/ans-math-11-okr-msk-2013-4.pdf) | 11 | 1 | — |
| 78e11bb5 | [2013 · Муниципальный](https://vos.olimpiada.ru/upload/files/Arhive_tasks/2013-14/okrug_tasks/math/ans-math-11-okr-msk-2013-4.pdf) | 11 | 2 | — |
| 51eabd02 | [2013 · Муниципальный](https://vos.olimpiada.ru/upload/files/Arhive_tasks/2013-14/okrug_tasks/math/ans-math-11-okr-msk-2013-4.pdf) | 11 | 3 | — |
| 0f6e50fe | [2013 · Муниципальный](https://vos.olimpiada.ru/upload/files/Arhive_tasks/2013-14/okrug_tasks/math/ans-math-11-okr-msk-2013-4.pdf) | 11 | 5 | 3a44080e26fc7ad752900688.png |

## ММО

| Начало UID | Источник условия | Класс | № | Файл V6 |
| --- | --- | ---: | ---: | --- |
| 5cab24c5 | [1958 · Заключительный](https://www.problems.ru/view_problem_details_new.php?id=78149) | 7 | 1 | — |
| 114a6a89 | [1959 · Заключительный](https://www.problems.ru/view_problem_details_new.php?id=78177) | 8 | 5 | — |
| c4b01b91 | [2019 · Заключительный](https://problems.ru/view_problem_details_new.php?id=66537) | 9 | 4 | — |
| 6011af3c | [2019 · Заключительный](https://problems.ru/view_problem_details_new.php?id=66539) | 9 | 6 | 09ffd7ede15cc370068cbb31.png |
| 3ebf4b6c | [2010 · Заключительный](https://www.problems.ru/view_problem_details_new.php?id=115501) | 9 | 4 | — |
| aab0d176 | [2010 · Заключительный](https://www.problems.ru/view_problem_details_new.php?id=115502) | 9 | 5 | 02750e7f3bbf542b5e3b3d99.png |
| 360b902c | [2009 · Заключительный](https://www.problems.ru/view_problem_details_new.php?id=111912) | 9 | 2 | 1c69b94c3733570f48b4314f.png |
| f2caac8e | [2009 · Заключительный](https://www.problems.ru/view_problem_details_new.php?id=111915) | 9 | 5 | 0ae8a085ab27df9d2cc1950a.png |
| 7e1a5337 | [2014 · Заключительный](https://www.problems.ru/view_problem_details_new.php?id=64723) | 10 | 5 | 0930d10c3558dc6e7428bf22.png |
| 881e7d6f | [1963 · Заключительный](https://www.problems.ru/view_problem_details_new.php?id=78505) | 10 | 4 | — |
| dfce40c3 | [1959 · Заключительный](https://www.problems.ru/view_problem_details_new.php?id=78203) | 10 | 5 | — |
| 400f4b39 | [2015 · Заключительный](https://www.problems.ru/view_problem_details_new.php?id=65210) | 11 | 4 | — |
| 3b698f98 | [2012 · Заключительный (день 2)](https://olympiads.mccme.ru/mmo/2012/75mmo.pdf) | 11 | 3 | 27a146f1cbbecff468e3e5ca.png |
| 049e44a9 | [2012 · Заключительный (день 2)](https://problems.ru/view_by_author.php?author=368&start=15) | 11 | 4 | 011214710f48714fa1575898.png |
| ed1a2634 | [2012 · Заключительный (день 2)](https://olympiads.mccme.ru/mmo/2012/75mmo.pdf) | 11 | 5 | — |
| 3a7cc075 | [2011 · Заключительный (день 2)](https://olympiads.mccme.ru/mmo/2011/74mmo.pdf) | 11 | 5 | 0104f1816ca5fa6c0e6c0742.png |
| 2bacf9a0 | [1963 · Заключительный](https://www.problems.ru/view_problem_details_new.php?id=78505) | 11 | 4 | — |

## Нерешённые вопросы

- [609d508bc1ddf906daa13e90f556480877e275f7c62155a3db2d6de4bcd0267f](https://olympiads.mccme.ru/vmo/2014/final/v14-1.pdf) — Финал ВсОШ за 2013 год, 10 класс. Условия № 1–3 повторяют листок 2014 года и уже представлены в нём под UID  d2734ba83, 243601983, 3978e5e26. Знак неравенства уточнён по оригиналу 2014 года. До восстановления состава варианта флаг остаётся.
- [400f4b390afe84be16ec330ac0b9db07cf4713bdaf83c2500002960a28ac7e48](https://www.problems.ru/view_problem_details_new.php?id=65210) — ММО, 2015 год, № 4. В тексте «только если» задано лишь необходимое условие. После 2015 года разрешено каждый январь оставлять ясным лишь 1 января. По буквальному правилу повтор в 2047 году не обязателен. Нужна проверка редакции условия у организаторов. Кадр 1d0596d9f0e22a9e0b47f11b.png не привязан.
- [5cab24c5e20b3cb2badcaf882f22b21f0d78ff66d68dac93be5462558a65613b](https://www.problems.ru/view_problem_details_new.php?id=78149) — ММО, 1958 год, 7 класс. В условии не уточнено отсутствие общих внутренних точек многоугольников. Без этого ограничения можно взять пять разных треугольников с общей стороной. Нужна сверка с принятыми в сборнике соглашениями.

Карточки b6973f36 и 4e59a64f не получили предложенных кадров V6 из-за несовпадения номеров, 7a3ffab3 — из-за различия в записи выражения. У 35a7d46b сохранён цветной оригинал, поскольку в чёрно-белом кадре нельзя различить указанный в условии красный цвет. Сверка остальных изображений и соседних задач за пределами перечисленных правок остаётся отдельной задачей.

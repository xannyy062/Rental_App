INSERT INTO amenities (id, code, name) VALUES
    ('00000000-0000-4000-8000-000000000601', 'wifi', 'Wi-Fi'),
    ('00000000-0000-4000-8000-000000000602', 'kitchen', 'Кухня'),
    ('00000000-0000-4000-8000-000000000603', 'parking', 'Парковка')
ON CONFLICT (code) DO NOTHING;

-- S7a: 학습 모델이 아닌 예상 월세 발행본과 예측 단계만 저장한다.
CREATE TABLE rent_model_release (
  active boolean PRIMARY KEY DEFAULT true CHECK (active),
  collected date NOT NULL,
  base_date date NOT NULL CHECK (base_date <= collected),
  manifest_sha256 text NOT NULL
    CHECK (manifest_sha256 ~ '^[0-9a-f]{64}$'),
  graph_sha256 text NOT NULL
    CHECK (graph_sha256 ~ '^[0-9a-f]{64}$'),
  source text NOT NULL CHECK (source IN ('model', 'baseline')),
  row_count integer NOT NULL CHECK (row_count > 0)
);

CREATE TABLE rent_model_prediction (
  building_key text NOT NULL,
  area_band text NOT NULL,
  deposit_man integer NOT NULL
    CHECK (deposit_man IN (500, 1000, 2000, 3000, 5000)),
  rent_pred_man numeric(8, 1) NOT NULL
    CHECK (rent_pred_man BETWEEN 0 AND 1000000),
  extrapolated boolean NOT NULL
    CHECK (extrapolated = (rent_pred_man = 0)),
  PRIMARY KEY (building_key, area_band, deposit_man),
  FOREIGN KEY (building_key, area_band)
    REFERENCES building_stats (building_key, area_band)
    ON DELETE CASCADE
);

GRANT SELECT ON rent_model_release, rent_model_prediction
  TO sari_read;

GRANT SELECT, INSERT, UPDATE, DELETE
  ON rent_model_release, rent_model_prediction
  TO sari_write;
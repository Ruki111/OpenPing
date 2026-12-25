import * as migration_20261203_121718_initial from './20261203_121718_initial';

export const migrations = [
  {
    up: migration_20261203_121718_initial.up,
    down: migration_20261203_121718_initial.down,
    name: '20261203_121718_initial'
  },
];

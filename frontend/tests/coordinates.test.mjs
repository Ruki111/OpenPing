import assert from 'node:assert/strict';
import { test } from 'node:test';
import { coordinatesError, parseCoordinates, parsePlaceName } from '../src/lib/coordinates.ts';

test('reads coordinates typed by hand', () => {
  assert.deepEqual(parseCoordinates(' 19.0596, 72.8295 '), ['19.0596', '72.8295']);
  assert.deepEqual(parseCoordinates('-33.86,151.2'), ['-33.86', '151.2']);
});

test('reads Google Maps links, preferring the place pin over the map centre', () => {
  const place = 'https://www.google.com/maps/place/Taj+Mahal/@27.1751,78.0421,17z/data=!3m1!4b1!4m6!3m5!1s0x0!8m2!3d27.1751448!4d78.0421422';
  assert.deepEqual(parseCoordinates(place), ['27.1751448', '78.0421422']);
  assert.deepEqual(parseCoordinates('https://www.google.com/maps/@12.9716,77.5946,15z'), ['12.9716', '77.5946']);
  assert.deepEqual(parseCoordinates('https://www.google.com/maps/search/?api=1&query=12.97,77.59'), ['12.97', '77.59']);
  assert.deepEqual(parseCoordinates('https://maps.google.com/?q=12.97%2C77.59'), ['12.97', '77.59']);
  assert.deepEqual(parseCoordinates('https://www.google.com/maps/search/12.97,+77.59?entry=ttu'), ['12.97', '77.59']);
  assert.deepEqual(parseCoordinates('https://www.google.com/maps/dir/?api=1&destination=12.97,77.59'), ['12.97', '77.59']);
});

test('a directions link means its destination, never its start', () => {
  assert.deepEqual(parseCoordinates('https://www.google.com/maps/dir/19.07,72.87/18.92,72.83/'), ['18.92', '72.83']);
  assert.deepEqual(parseCoordinates('https://www.google.com/maps/dir/19.07,72.87/18.92,72.83/@18.9,72.8,12z/data=!4m2'), ['18.92', '72.83']);
  assert.deepEqual(parseCoordinates('https://www.google.com/maps/dir//18.92%2C+72.83/'), ['18.92', '72.83']);
  // A named destination: neither the start nor the map's centre is that place.
  assert.equal(parseCoordinates('https://www.google.com/maps/dir/19.07,72.87/Taj+Mahal/@27.1,78.0,12z'), null);
});

test('an address that starts with numbers is not coordinates', () => {
  assert.equal(parseCoordinates('https://maps.google.com/?q=12,+5th+Main+Road'), null);
  assert.equal(parseCoordinates('https://maps.google.com/?q=12,+5+Main+Road'), null);
  assert.equal(parseCoordinates('https://maps.google.com/?q=12%2C%205th%20Main'), null);
  assert.deepEqual(parseCoordinates('https://www.google.com/maps/search/12,+5th+Main+Rd,+Bengaluru/@12.97,77.59,15z'), ['12.97', '77.59']);
  assert.deepEqual(parseCoordinates('https://www.google.com/maps/place/12,+5th+Main+Rd/@12.97,77.59,17z'), ['12.97', '77.59']);
  assert.deepEqual(parseCoordinates('https://maps.google.com/?q=12.97,+77.59&z=15'), ['12.97', '77.59']);
  assert.deepEqual(parseCoordinates('https://maps.google.com/?q=12.97%2C%2077.59#map'), ['12.97', '77.59']);
  assert.deepEqual(parseCoordinates('https://www.google.com/maps/place/12.97,77.59/@12.9,77.5,17z'), ['12.97', '77.59']);
});

test('rejects what is not a place on Earth, and links without coordinates', () => {
  assert.equal(parseCoordinates('95.1, 72.8'), null);
  assert.equal(parseCoordinates('19.05, 181.2'), null);
  assert.equal(parseCoordinates('https://maps.app.goo.gl/AbC123'), null);
  assert.equal(parseCoordinates('https://maps.google.com/?q=Taj+Mahal'), null);
  assert.equal(parseCoordinates('hello'), null);
});

test('reads the place name from a link', () => {
  assert.equal(parsePlaceName('https://www.google.com/maps/place/Taj+Mahal/@27.17,78.04,17z'), 'Taj Mahal');
  assert.equal(parsePlaceName('https://www.google.com/maps/place/Caf%C3%A9+Mondegar/@18.92,72.83'), 'Café Mondegar');
  assert.equal(parsePlaceName('https://www.google.com/maps/place/27.17,78.04/@27.17,78.04'), undefined);
  assert.equal(parsePlaceName('https://www.google.com/maps/@27.17,78.04,15z'), undefined);
  assert.equal(parsePlaceName('https://www.google.com/maps/place/100%/@27.17,78.04'), undefined);
});

test('short links get their own explanation', () => {
  assert.match(coordinatesError('https://maps.app.goo.gl/AbC123'), /Short links/);
  assert.match(coordinatesError('hello'), /No location found/);
});

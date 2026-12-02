import math
import unittest

from core.xinput import PadState
from engine.gamepad_mapper import GamepadMapper, normalize_config
from engine.gyro import (G, GyroProcessor, aim_scale, normalize_gyro, shake_threshold,
                         tilt_angles)

FLAT = (0.0, G, 0.0)                         # lying flat, face up
STILL = (0.0, 0.0, 0.0)


def deg(v):
    return math.radians(v)


def tilted(roll=0.0, pitch=0.0):
    """Accelerometer reading for a controller tilted by roll / pitch degrees."""
    r, p = math.radians(roll), math.radians(pitch)
    return (-math.sin(r) * G, math.cos(r) * math.cos(p) * G, -math.sin(p) * G)


def cfg(**kw):
    return normalize_gyro(dict({'mode': 'aim', 'smoothing': 0, 'deadzone': 0}, **kw))


class GyroTests(unittest.TestCase):
    def test_normalize_clamps_and_filters(self):
        c = normalize_gyro({'mode': 'aim', 'activation': 'hold', 'button': 'Start', 'sensitivity': 500,
                            'deadzone': -4, 'angle': 5, 'axis': 'pitch', 'actions': {'left': 'a', 'spin': 'x'}})
        self.assertEqual((c['mode'], c['activation'], c['button']), ('aim', 'hold', 'LB'))
        self.assertEqual((c['sensitivity'], c['deadzone'], c['angle'], c['axis']), (100, 0, 10, 'yaw'))
        self.assertEqual(c['actions'], {'left': 'a'})
        blank = normalize_gyro(None)                              # never set up: shows 鼠标, does nothing
        self.assertEqual((blank['mode'], blank['configured']), ('aim', False))
        self.assertEqual(GyroProcessor().step(blank, ((0.0, 1.0, 0.0), FLAT)).mouse, (0.0, 0.0))

    def test_tilt_angle_signs(self):
        roll, pitch = tilt_angles(tilted(roll=20))
        self.assertAlmostEqual(roll, 20, places=3)
        self.assertAlmostEqual(tilt_angles(tilted(pitch=15))[1], 15, places=3)

    def test_aim_turn_left_moves_pointer_left_and_scales_with_sensitivity(self):
        p = GyroProcessor()
        out = p.step(cfg(), ((0.0, deg(10), 0.0), FLAT))          # yaw +10°/s = turning left
        self.assertAlmostEqual(out.mouse[0], -10 * aim_scale(50), places=3)
        self.assertAlmostEqual(out.mouse[1], 0.0, places=6)
        up = GyroProcessor().step(cfg(invert_y=False), ((deg(10), 0.0, 0.0), FLAT))
        self.assertLess(up.mouse[1], 0)                                  # front up → pointer up
        inv = GyroProcessor().step(cfg(invert_y=True), ((deg(10), 0.0, 0.0), FLAT))
        self.assertGreater(inv.mouse[1], 0)
        roll = GyroProcessor().step(cfg(axis='roll'), ((0.0, 0.0, deg(-10)), FLAT))
        self.assertGreater(roll.mouse[0], 0)                             # roll right → pointer right

    def test_aim_deadzone_and_drift_learning(self):
        p = GyroProcessor()
        self.assertEqual(p.step(cfg(deadzone=5), ((0.0, deg(4), 0.0), FLAT)).mouse, (0.0, 0.0))
        drift = (deg(1.0), deg(-1.5), 0.0)                               # still controller with bias
        for _ in range(400):
            p.step(cfg(deadzone=0), (drift, FLAT), dt=1 / 60)
        self.assertAlmostEqual(p.bias[1], drift[1], delta=deg(0.1))
        out = p.step(cfg(deadzone=0), (drift, FLAT))
        self.assertLess(abs(out.mouse[0]), 2.0)                          # drift no longer moves the pointer

    def test_calibrate_sets_bias_and_neutral(self):
        p = GyroProcessor()
        p.calibrate([(0.01, 0.02, 0.0), (0.03, 0.02, 0.0)], tilted(roll=10))
        self.assertAlmostEqual(p.bias[0], 0.02)
        out = p.step(cfg(mode='tilt_stick', angle=30), ((0.02, 0.02, 0.0), tilted(roll=10)))
        self.assertEqual(out.stick, ('R', (0.0, 0.0)))                   # neutral = calibrated pose

    def test_hold_activation_consumes_button_and_recentres_tilt(self):
        c = cfg(mode='tilt_stick', activation='hold', button='LB', angle=30, deadzone=0, stick='L')
        self.assertEqual((c['mode'], c['stick_by']), ('stick', 'tilt'))          # old name migrates
        p = GyroProcessor()
        out = p.step(c, (STILL, tilted(roll=25)))
        self.assertFalse(out.active)
        self.assertEqual(out.consumed, 'LB')
        out = p.step(c, (STILL, tilted(roll=25)), buttons={'LB'})         # neutral = where you started
        self.assertEqual(out.stick, ('L', (0.0, 0.0)))
        out = p.step(c, (STILL, tilted(roll=40)), buttons={'LB'})
        self.assertAlmostEqual(out.stick[1][0], 0.5, places=2)           # 15° of 30°

    def test_turn_stick_follows_turning_speed_and_recentres(self):
        from engine.gyro import turn_full_rate
        c = cfg(mode='stick', stick_by='turn', sensitivity=50)
        p = GyroProcessor()
        half = turn_full_rate(50) / 2
        out = p.step(c, ((0.0, deg(-half), 0.0), FLAT))                 # turning right at half speed
        self.assertEqual(out.stick[0], 'R')
        self.assertAlmostEqual(out.stick[1][0], 0.5, places=2)
        out = p.step(c, ((deg(turn_full_rate(50) * 2), 0.0, 0.0), FLAT))  # fast nose-up: clamps to full
        self.assertAlmostEqual(out.stick[1][1], 1.0, places=3)
        self.assertEqual(p.step(c, (STILL, FLAT)).stick, ('R', (0.0, 0.0)))   # stop turning → centre

    def test_toggle_activation(self):
        c = cfg(activation='toggle', button='R3')
        p = GyroProcessor()
        self.assertTrue(p.step(c, (STILL, FLAT), buttons={'R3'}).active)
        self.assertTrue(p.step(c, (STILL, FLAT)).active)
        self.assertFalse(p.step(c, (STILL, FLAT), buttons={'R3'}).active)

    def test_tilt_keys_with_hysteresis(self):
        c = cfg(mode='tilt_keys', angle=20)
        p = GyroProcessor()
        p.step(c, (STILL, FLAT))
        self.assertEqual(p.step(c, (STILL, tilted(roll=22))).directions, {'right'})
        self.assertEqual(p.step(c, (STILL, tilted(roll=18))).directions, {'right'})   # within hysteresis
        self.assertEqual(p.step(c, (STILL, tilted(roll=16))).directions, set())
        self.assertEqual(p.step(c, (STILL, tilted(pitch=-25))).directions, {'down'})

    def test_shake_fires_once_with_cooldown(self):
        c = cfg(mode='shake', sensitivity=50)
        p = GyroProcessor()
        hard = (0.0, G + shake_threshold(50) + 1, 0.0)
        self.assertEqual(p.step(c, (STILL, hard), dt=0.01).directions, {'shake'})
        self.assertEqual(p.step(c, (STILL, FLAT), dt=0.05).directions, {'shake'})     # held briefly
        self.assertEqual(p.step(c, (STILL, FLAT), dt=0.1).directions, set())
        self.assertEqual(p.step(c, (STILL, hard), dt=0.05).directions, set())         # cooldown

    def test_mapper_routes_gyro_to_pointer_keys_and_drops_activation_button(self):
        mapper = GamepadMapper(normalize_config({'enabled': True, 'controllers': {'1': {
            'gyro': {'mode': 'tilt_keys', 'angle': 20, 'activation': 'hold', 'button': 'LB',
                     'actions': {'right': 'd', 'left': 'gp:X'}}}}}))
        pad = PadState(connected=True, buttons=frozenset({'LB'}))
        out = mapper.update({'1': pad}, {'1': (STILL, FLAT)})
        self.assertNotIn('LB', out.buttons)                             # consumed, not forwarded
        out = mapper.update({'1': pad}, {'1': (STILL, tilted(roll=25))})
        self.assertEqual(out.actions, [('d', 'p')])
        out = mapper.update({'1': pad}, {'1': (STILL, tilted(roll=-25))})
        self.assertIn('X', out.buttons)
        self.assertEqual(out.actions, [('d', 'r')])
        aim = GamepadMapper(normalize_config({'controllers': {'1': {'gyro': {'mode': 'aim', 'smoothing': 0,
                                                                              'deadzone': 0}}}}))
        out = aim.update({'1': PadState(connected=True)}, {'1': ((0.0, deg(-10), 0.0), FLAT)})
        self.assertGreater(out.mouse[0], 0)
        self.assertIn('1', out.gyro)


if __name__ == '__main__':
    unittest.main()

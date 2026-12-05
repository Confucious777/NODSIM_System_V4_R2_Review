"""Field Newton adapter that protects trace component directions at the lower bound."""
import numpy as np
import nodsim_solver.simulation as simulation
from nodsim_solver.engine import Engine, Nonconvergence


class FieldEngine(Engine):
    def step(self, h, controls, options, iteration_log):
        x = self.x.copy()
        old = self.stock(x)
        scale = np.column_stack((np.maximum(old, .05*self.pv[:,None]), np.ones(len(x))))
        for k in range(options['max_newton']+1):
            props = self.props(x)
            residual, flow = self.residual(x,props,old,h,controls)
            error = float(np.max(np.abs(residual/scale)))
            record = [k,error,0]
            iteration_log.append(record)
            if np.isfinite(error) and error <= options['tol']:
                self.x = x
                return k,props,flow,error
            if k == options['max_newton'] or not np.isfinite(error):
                break
            matrix = self.jacobian(x,props,old,h,controls,residual,scale)
            try:
                delta = self.linear.solve(matrix, -(residual/scale).ravel()).reshape(x.shape)
            except (np.linalg.LinAlgError,ValueError,RuntimeError) as exc:
                raise Nonconvergence(f'linear solve: {exc}') from exc
            # A sign error at trace concentration can force the same global step
            # reduction as a material negative concentration. Here the direction
            # can move a trace component to zero. Accepted residuals stay unchanged.
            concentration = x[:,1:]
            direction = delta[:,1:]
            active = (concentration < 1e-12) & (np.abs(direction) < 1e-12) & (direction < -concentration)
            direction[active] = -concentration[active]
            for ls in range(22):
                record[2] = ls
                proposed = x + (0.5**ls)*delta
                if self.admissible(proposed):
                    trial,_ = self.residual(proposed,self.props(proposed),old,h,controls)
                    if np.max(np.abs(trial/scale)) < error:
                        x = proposed
                        break
            else:
                break
        raise Nonconvergence(f'Newton residual={error:.6g}, dt={h:g}')


def simulate_field(*args, selective=False, **kwargs):
    """Use the field numerical adaptation while retaining the frozen public solver."""
    previous=simulation.Engine
    if selective:
        from nodsim_field.selective_well import SelectiveEngine
        simulation.Engine=SelectiveEngine
    else:
        simulation.Engine=FieldEngine
    try:
        return simulation.simulate(*args, **kwargs)
    finally:
        simulation.Engine=previous
